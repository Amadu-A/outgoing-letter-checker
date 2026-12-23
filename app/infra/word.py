# app/infra/word.py
"""Чтение OOXML без перезаписи архива. Координаты относятся к видимому тексту абзаца."""

import re
from io import BytesIO
from pathlib import PurePosixPath
from zipfile import BadZipFile, ZipFile

from lxml import etree as et

from app.domain.core import Problem, digest, require

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
DOC = "word/document.xml"
ALT = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
HIDDEN = {W + "del", W + "moveFrom", ALT + "Fallback"}
ON = {"1", "true", "on"}


def xml(data: bytes) -> et._Element:
    """Запрещает загрузку DTD и внешних сущностей даже в отношениях."""
    root = et.fromstring(
        data, parser=et.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    )
    require(not root.getroottree().docinfo.doctype, "Запрещён DTD", 415)
    return root


def unpack(data: bytes, limit: int) -> dict[str, bytes]:
    """Проверяет пути, сигнатуру, размер и CRC до передачи документа конвертеру."""
    try:
        with ZipFile(BytesIO(data)) as archive:
            items = archive.infolist()
            require(
                len(items) <= 5000 and sum(i.file_size for i in items) <= limit,
                "Превышен размер DOCX после распаковки",
                413,
            )
            parts = {}
            for info in items:
                path = info.filename
                require(
                    not re.search(r"(^/|\\|:|(^|/)\.\.(/|$))", path)
                    and path not in parts
                    and not info.flag_bits & 1,
                    "Недопустимый путь или защищённый архив",
                    415,
                )
                require(
                    not re.search(r"vbaproject|activex|embeddings/|\.bin$|altchunk", path, re.I),
                    "Активное содержимое не поддерживается",
                    415,
                )
                parts[path] = archive.read(info)
            require(
                DOC in parts
                and b"wordprocessingml.document.main+xml" in parts.get("[Content_Types].xml", b""),
                "Ожидался DOCX без макросов",
                415,
            )
            for path, raw in parts.items():
                if path.endswith(".rels"):
                    for link in xml(raw):
                        if link.get("TargetMode") == "External":
                            require(
                                link.get("Type", "").endswith("/hyperlink"),
                                "Внешняя зависимость документа",
                                415,
                            )
                if path.endswith(".xml"):
                    require(b"macroenabled" not in raw.lower(), "Макросы запрещены", 415)
            return parts
    except (BadZipFile, RuntimeError, et.XMLSyntaxError, ValueError, NotImplementedError) as err:
        raise Problem("Повреждённый архив DOCX", 415) from err


def value(parent: et._Element, key: str, default: str = "") -> str:
    """Получает значение свойства Word с учётом отсутствующего узла."""
    node = parent.find(W + key)
    return node.get(W + "val", default) if node is not None else default


def properties(node: et._Element | None) -> dict:
    """Приводит полу-пункты, относительную высоту и twips к явным единицам."""
    result = {}
    if node is None:
        return result
    for part in node:
        name = part.tag.split("}")[-1] if isinstance(part.tag, str) else ""
        val = part.get(W + "val")
        if name == "rFonts":
            font = part.get(W + "hAnsi") or part.get(W + "ascii")
            if font:
                result["font"] = font
        if name == "sz" and val:
            result["size"] = int(val) / 2
        if name in ("b", "i", "u", "keepNext", "keepLines", "vanish", "webHidden"):
            result[name] = val not in ("0", "false", "off", "none")
        if name == "jc":
            result["align"] = val
        if name == "ind":
            for k, prop in [
                ("left", "left"),
                ("start", "left"),
                ("firstLine", "first"),
                ("hanging", "first"),
            ]:
                if W + k in part.attrib:
                    result[prop] = int(part.get(W + k)) * (-1 if k == "hanging" else 1)
        if name == "spacing" and W + "line" in part.attrib:
            result["line"] = int(part.get(W + "line"))
            result["lineRule"] = part.get(W + "lineRule", "auto")
        if name == "numPr":
            result["list"] = value(part, "numId") != "0"
    return result


class Styles:
    """Вычисляет каскад стилей каждого фрагмента с указанием источника свойств."""

    def __init__(self, source: bytes):
        """Индексирует определения и стили по умолчанию по их ID."""
        root = xml(source)
        self.styles = {n.get(W + "styleId"): n for n in root.findall(W + "style")}
        self.normal = next(
            (
                k
                for k, n in self.styles.items()
                if n.get(W + "type") == "paragraph" and n.get(W + "default") in ON
            ),
            "Normal",
        )
        self.base = {
            "left": 0,
            "first": 0,
            "align": "left",
            "line": 240,
            "lineRule": "auto",
            "b": False,
            "i": False,
            "u": False,
        }
        for tag in ("pPr", "rPr"):
            self.base.update(properties(root.find(f"{W}docDefaults/{W}{tag}Default/{W}{tag}")))

    def effective(
        self, node: et._Element, base: dict, origin: dict, run: bool = False
    ) -> tuple[dict, dict]:
        """Накладывает цепочку basedOn и прямое форматирование без циклов."""
        props = node.find(W + ("rPr" if run else "pPr"))
        default = "" if run else self.normal
        key = value(props, "rStyle" if run else "pStyle", default) if props is not None else default
        chain = []
        while key and key in self.styles and key not in chain:
            chain.append(key)
            key = value(self.styles[key], "basedOn")
        data, sources = base.copy(), origin.copy()
        for style in reversed(chain):
            for tag in ("rPr",) if run else ("pPr", "rPr"):
                layer = properties(self.styles[style].find(W + tag))
                data.update(layer)
                sources.update(dict.fromkeys(layer, "Стиль " + style))
        layer = properties(props)
        data.update(layer)
        sources.update(dict.fromkeys(layer, "Прямое форматирование"))
        return data, sources


def visible(node: et._Element) -> bool:
    """Отсекает удалённые редакции и резервные копии альтернативной разметки."""
    return not any(x.tag in HIDDEN for x in node.iterancestors())


def paragraph(
    node: et._Element, styles: Styles, key: str, index: int, stack: list
) -> tuple[dict, list]:
    """Различает коды и результаты полей, не включает вложенную рамку дважды."""
    fmt, origin = styles.effective(node, styles.base, dict.fromkeys(styles.base, "Word / docDefaults"))
    strings = []
    spans = []
    nodes = []
    names = []
    offset = 0
    for run_no, run in enumerate(node.iter(W + "r")):
        if next(run.iterancestors(W + "p"), None) != node or not visible(run):
            continue
        ancestors = {x.tag for x in run.iterancestors()}
        unsafe = bool(
            ancestors & {W + "hyperlink", W + "fldSimple", W + "sdt", W + "ins", W + "moveTo"}
        )
        style, sources = styles.effective(run, fmt, origin, True)
        hidden = style.get("vanish") or style.get("webHidden")
        for t in run:
            if t.tag == W + "fldChar":
                kind = t.get(W + "fldCharType")
                if kind == "begin":
                    ff = t.find(W + "ffData")
                    name = value(ff, "name") if ff is not None else ""
                    stack.append([name, False])
                    if name:
                        names.append(name)
                elif kind == "separate" and stack:
                    stack[-1][1] = True
                elif kind == "end" and stack:
                    stack.pop()
            if hidden or any(not entry[1] for entry in stack):
                continue
            val = (
                t.text
                if t.tag == W + "t"
                else {W + "tab": "\t", W + "br": "\n", W + "cr": "\n", W + "noBreakHyphen": "‑"}.get(
                    t.tag
                )
            )
            if not val:
                continue
            locked = unsafe or bool(stack) or t.tag != W + "t"
            spans.append(
                dict(
                    run=run_no,
                    start=offset,
                    end=offset + len(val),
                    fmt=style,
                    origin=sources,
                    locked=locked,
                    field=stack[-1][0] if stack else "",
                )
            )
            strings.append(val)
            nodes.append(t)
            offset += len(val)
    context = [
        x.tag.split("}")[-1]
        for x in node.iterancestors()
        if x.tag in (W + "tc", W + "tbl", W + "txbxContent", W + "sdt")
    ]
    return dict(
        id=key,
        paragraph=index,
        text="".join(strings),
        spans=spans,
        fields=names,
        context=context,
        fmt=fmt,
        origin=origin,
    ), nodes


class Word:
    """Открытый пакет и индекс узлов. Файл остаётся в памяти, ссылки не исполняются."""

    def __init__(self, data: bytes, limit: int):
        """Читает все секции и однократно каждую часть колонтитулов."""
        self.parts = unpack(data, limit)
        self.sha = digest(data)
        self.roots = {}
        self.blocks = []
        self.nodes = {}
        self.notes = []
        self.signed = (
            any("signature" in p.lower() or "xmldsig" in p.lower() for p in self.parts)
            or b"digital-signature" in self.parts["[Content_Types].xml"].lower()
        )
        settings = xml(self.parts.get("word/settings.xml", b"<root/>"))
        protection = settings.find(W + "documentProtection")
        self.protected = protection is not None and protection.get(W + "enforcement", "1") in ON
        if self.protected:
            self.notes.append("В Word включена защита")
        styles = Styles(self.parts.get("word/styles.xml", b"<root/>"))
        self.styles = list(styles.styles)
        self.sections = []
        self.pictures = {}
        for path in [DOC] + sorted(
            k for k in self.parts if re.fullmatch("word/(header|footer)[0-9]+.xml", k)
        ):
            root = xml(self.parts[path])
            codes = "".join(t.text or "" for t in root.iter(W + "instrText"))
            codes += " " + " ".join(t.get(W + "instr", "") for t in root.iter(W + "fldSimple"))
            require(
                not re.search(
                    r"(?:DDE(?:AUTO)?|INCLUDETEXT|INCLUDEPICTURE|LINK)\s",
                    codes.upper().replace("HYPERLINK", ""),
                    re.I,
                ),
                "Внешнее поле Word запрещено",
                415,
            )
            self.roots[path] = root
            if any(
                n.tag
                in {
                    W + "ins",
                    W + "del",
                    W + "moveFrom",
                    W + "moveTo",
                    W + "pPrChange",
                    W + "rPrChange",
                }
                for n in root.iter()
            ):
                self.protected = True
                self.notes.append("Незавершённые правки Word")
            if any(
                n.tag in {W + "altChunk", W + "object", W + "sdt", W + "txbxContent", W + "customXml"}
                for n in root.iter()
            ):
                self.notes.append("Сложная разметка требует сверки")
            if any("signatureline" in str(n.tag).lower() for n in root.iter()):
                self.signed = True
            stack = []
            for index, p in enumerate(root.iter(W + "p"), 1):
                if not visible(p):
                    continue
                key = f"{path}:{index}"
                block, nodes = paragraph(p, styles, key, index, stack)
                self.nodes[key] = (p, nodes)
                self.blocks.append(block)
            if stack:
                self.protected = True
                self.notes.append("Поле Word не закрыто")
            self._pictures(path, root)
        self._sections()
        require(self.blocks, "Пустой документ Word", 415)

    def _pictures(self, path: str, root: et._Element) -> None:
        """Сохраняет связи изображений, их типы и физические размеры."""
        rels = str(PurePosixPath(path).parent / "_rels" / (PurePosixPath(path).name + ".rels"))
        targets = {
            r.get("Id"): r.get("Target")
            for r in xml(self.parts.get(rels, b"<r/>"))
            if r.get("Type", "").endswith("/image")
        }
        images = []
        for node in root.iter():
            rid = node.get(REL + "embed") or node.get(REL + "id")
            if rid not in targets or not visible(node):
                continue
            target = targets[rid]
            media = target[1:] if target.startswith("/") else "word/" + target
            require(media in self.parts, "Разорванная связь рисунка", 415)
            drawing = next(node.iterancestors(W + "drawing"), None)
            extent = drawing.find(".//{*}extent") if drawing is not None else None
            size = [int(extent.get(k)) for k in ("cx", "cy")] if extent is not None else []
            images.append(dict(path=media, sha=digest(self.parts[media]), size=size))
        if images:
            self.pictures[path] = images

    def _sections(self) -> None:
        """Разрешает наследование ссылок первой, чётных и остальных страниц."""
        refs = {}
        rels = xml(self.parts.get("word/_rels/document.xml.rels", b"<r/>"))
        targets = {r.get("Id"): r.get("Target") for r in rels}
        for sect in self.roots[DOC].iter(W + "sectPr"):
            if not visible(sect):
                continue
            margins = sect.find(W + "pgMar")
            for key in ("header", "footer"):
                for r in sect.findall(W + key + "Reference"):
                    refs[key + "_" + r.get(W + "type", "default")] = targets.get(r.get(REL + "id"), "")
            self.sections.append(
                dict(
                    margins=[int(margins.get(W + k, "0")) for k in ("left", "right", "top", "bottom")]
                    if margins is not None
                    else [],
                    refs=refs.copy(),
                    first=sect.find(W + "titlePg") is not None,
                )
            )

    def fingerprint(self) -> dict:
        """Признаки для выбора эталона даже у переименованного письма."""
        return dict(
            media=sorted(
                img["sha"] for p, images in self.pictures.items() if "header" in p for img in images
            ),
            margins=self.sections[0]["margins"] if self.sections else [],
            fields=[name for b in self.blocks for name in b["fields"]],
            headers=[
                b["text"].strip()
                for b in self.blocks
                if "header" in b["id"] and b["text"].strip() and not b["fields"]
            ],
        )

    def report(self) -> dict:
        """Строит приватную опись, не включая в журнал текст и коды полей."""
        return dict(
            sha256=self.sha,
            sections=self.sections,
            features=self.fingerprint(),
            styles=self.styles,
            pictures=self.pictures,
            bookmarks=sum(len(list(t.iter(W + "bookmarkStart"))) for t in self.roots.values()),
            fonts=sorted({str(s["fmt"].get("font", "?")) for b in self.blocks for s in b["spans"]}),
            blocks=[
                dict(
                    id=b["id"],
                    length=len(b["text"]),
                    fields=b["fields"],
                    context=b["context"],
                    fmt=b["fmt"],
                )
                for b in self.blocks
            ],
            limitations=list(set(self.notes)),
            signed=self.signed,
            protected=self.protected,
        )

    def directory(self) -> dict:
        """Собирает разорванные между runs ссылки как непрозрачный текст."""
        links = {}
        for tr in self.roots[DOC].iter(W + "tr"):
            cells = [
                "".join(n.text or "" for n in c.iter(W + "t") if visible(n)).strip()
                for c in tr.findall(W + "tc")
            ]
            if len(cells) == 2 and cells[1].lower().startswith("e1cib/"):
                links[cells[0]] = cells[1]
        return links
