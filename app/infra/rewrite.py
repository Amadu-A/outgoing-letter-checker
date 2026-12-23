# app/infra/rewrite.py
"""Адресные изменения XML. Контроль остальных частей, полей и текста после повторного чтения."""

from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from lxml import etree as et

from app.domain.core import digest, require
from app.domain.text import allowed
from app.infra.word import W, Word, properties

ORDER = {
    "pPr": [
        "pStyle",
        "keepNext",
        "keepLines",
        "pageBreakBefore",
        "numPr",
        "pBdr",
        "tabs",
        "spacing",
        "ind",
        "jc",
        "rPr",
        "sectPr",
    ],
    "rPr": ["rStyle", "rFonts", "b", "bCs", "i", "iCs", "color", "sz", "szCs", "u", "lang"],
}


def child(parent: et._Element, name: str) -> et._Element:
    """Создаёт недостающее прямое свойство на позиции, предусмотренной схемой."""
    node = parent.find(W + name)
    if node is None:
        node = et.Element(W + name)
        order = ORDER.get(parent.tag.split("}")[-1], [])
        pos = 0
        if name in order:
            later = {W + x for x in order[order.index(name) + 1 :]}
            pos = next((i for i, n in enumerate(parent) if n.tag in later), len(parent))
        parent.insert(pos, node)
    return node


def property_edit(p: et._Element, nodes: list, edit: dict) -> None:
    """Меняет только указанный run либо одно свойство абзаца."""
    key = edit["key"]
    val = edit["value"]
    if key in ("first", "left", "align", "line"):
        pr = child(p, "pPr")
        if key == "align":
            child(pr, "jc").set(W + "val", val)
        elif key == "line":
            child(pr, "spacing").attrib.update({W + "line": str(val), W + "lineRule": "auto"})
        else:
            ind = child(pr, "ind")
            ind.attrib.pop(W + ("hanging" if key == "first" else "start"), None)
            ind.set(W + ("firstLine" if key == "first" else "left"), str(val))
    else:
        pr = child(nodes[edit["span"]].getparent(), "rPr")
        if key == "font":
            fonts = child(pr, "rFonts")
            for name in ("ascii", "hAnsi"):
                fonts.attrib.pop(W + name + "Theme", None)
                fonts.set(W + name, val)
        elif key == "size":
            child(pr, "sz").set(W + "val", str(int(val * 2)))
        else:
            require(key in ("u", "i", "b"), "Неизвестный вид оформления")
            child(pr, key).set(W + "val", "1" if val else "0")


def replace(block: dict, nodes: list, edit: dict) -> None:
    """Заменяет диапазон, сохраняя узлы разных runs, закладки и соседние фрагменты."""
    start, end = edit["start"], edit["end"]
    require(block["text"][start:end] == edit["old"] and start < end, "Не совпадает диапазон")
    new = edit["value"]
    for span, t in zip(block["spans"], nodes, strict=True):
        if span["end"] <= start or span["start"] >= end:
            continue
        require(not span["locked"] and t.tag == W + "t", "Поле или ссылка защищены")
        a = max(0, start - span["start"])
        b = min(span["end"], end) - span["start"]
        width = b - a if span["end"] < end else len(new)
        t.text = t.text[:a] + new[:width] + t.text[b:]
        if t.text != t.text.strip():
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
        new = new[width:]


def header_edits(original: Word, target: Word, old: dict) -> list[dict]:
    """Допускает только однозначную замену размеченного статического блока шапки."""
    fixes = []
    if not old or len(original.sections) != 1 or len(target.sections) != 1:
        return []
    for kind in ("header_first", "header_default", "header_even"):
        p, q = [d.sections[0]["refs"].get(kind) for d in (original, target)]
        if bool(p) != bool(q):
            return []
        if not p:
            continue
        src, dest = "word/" + p, "word/" + q
        x, y = original.pictures.get(src, []), target.pictures.get(dest, [])
        if x or y:
            if len(x) != 1 or len(y) != 1:
                return []
            a, b = x[0], y[0]
            if a["sha"] == b["sha"]:
                continue
            if (
                a["sha"] not in old["media"]
                or not a["size"]
                or not b["size"]
                or a["path"].split(".")[-1] != b["path"].split(".")[-1]
            ):
                return []
            if sum(i["path"] == a["path"] for group in original.pictures.values() for i in group) != 1:
                return []
            if any(abs(u - v) > max(u, v) * 0.09 for u, v in zip(a["size"], b["size"], strict=True)):
                return []
            fixes.append(
                dict(
                    key="image",
                    path=a["path"],
                    old=a["sha"],
                    target=b["path"],
                    value=b["sha"],
                    block=src + ":1",
                )
            )
        left = [b for b in original.blocks if b["id"].startswith(src + ":") and b["text"].strip()]
        right = [b for b in target.blocks if b["id"].startswith(dest + ":") and b["text"].strip()]
        if left or right:
            if len(left) != 1 or len(right) != 1:
                return []
            a, b = left[0], right[0]
            if a["text"] == b["text"]:
                continue
            if a["text"] not in old["headers"] or any(
                not t["text"].startswith("Отправитель: ")
                or t["fields"]
                or any(s["locked"] for s in t["spans"])
                for t in (a, b)
            ):
                return []
            fixes.append(
                dict(
                    key="header",
                    block=a["id"],
                    old=a["text"],
                    value=b["text"],
                    start=0,
                    end=len(a["text"]),
                )
            )
    return fixes


def rewrite(doc: Word, edits: list[dict], limit: int, target: Word | None = None) -> tuple[bytes, Word]:
    """Сверяет адреса и выбранные изменения. Возвращает проверенный пакет и его новую карту."""
    require(not doc.signed and not doc.protected and edits, "Запись этого документа запрещена")
    blocks = {b["id"]: b for b in doc.blocks}
    expected = {k: b["text"] for k, b in blocks.items()}
    parts = doc.parts.copy()
    dirty = set()
    bounds = {}
    for edit in sorted(edits, key=lambda e: -e.get("start", 0)):
        key = edit["block"]
        require(key in blocks, "Не найден блок")
        block = blocks[key]
        p, nodes = doc.nodes[key]
        if edit["key"] == "image":
            require(
                target
                and digest(parts[edit["path"]]) == edit["old"]
                and digest(target.parts[edit["target"]]) == edit["value"],
                "Изображение изменилось",
            )
            parts[edit["path"]] = target.parts[edit["target"]]
            continue
        if edit["key"] in ("text", "header"):
            a, b = edit["start"], edit["end"]
            require(0 <= a < b <= bounds.get(key, len(block["text"])), "Пересечение изменений")
            bounds[key] = a
            if edit["key"] == "text":
                require(allowed(block["text"], a, b, edit["value"]), "Изменение смысла запрещено")
            else:
                require(
                    target and edit["value"] in target.fingerprint()["headers"] and "header" in key,
                    "Чужая шапка",
                )
            replace(block, nodes, edit)
            expected[key] = expected[key][:a] + edit["value"] + expected[key][b:]
        else:
            property_edit(p, nodes, edit)
        dirty.add(key.split(":")[0])
    for name in dirty:
        parts[name] = et.tostring(
            doc.roots[name], encoding="UTF-8", xml_declaration=True, standalone=True
        )
    stream = BytesIO()
    with ZipFile(stream, "w", compression=ZIP_DEFLATED) as out:
        for path, raw in parts.items():
            out.writestr(ZipInfo(path), raw, compress_type=ZIP_DEFLATED)
    data = stream.getvalue()
    reopened = Word(data, limit)
    actual = {b["id"]: b for b in reopened.blocks}
    require(
        expected == {k: b["text"] for k, b in actual.items()}
        and reopened.sections == doc.sections
        and reopened.parts == parts,
        "Изменились соседние фрагменты",
    )
    require(reopened.fingerprint()["fields"] == doc.fingerprint()["fields"], "Повреждены поля формы")
    for e in edits:
        b = actual[e["block"]]
        if e["key"] in ("text", "header", "image"):
            continue
        fmt = b["fmt"]
        if "span" in e:
            run_no = blocks[e["block"]]["spans"][e["span"]]["run"]
            run = list(reopened.nodes[e["block"]][0].iter(W + "r"))[run_no]
            fmt = properties(run.find(W + "rPr"))
        require(fmt.get(e["key"]) == e["value"], "Свойство не применено")
    return data, reopened
