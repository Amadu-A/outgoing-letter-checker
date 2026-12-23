# app/infra/documents.py
"""Композиция разбора, печати, координат, правил и точечной записи для одного файла."""

from copy import deepcopy

from app.application.ports import Files, Proofreader
from app.application.timing import timed
from app.config import Settings
from app.domain.checks import formatting, manual, requisites, role
from app.domain.core import Problem, canonical, digest, require
from app.domain.profiles import detect
from app.domain.text import issue
from app.infra.printing import Printout, normalized
from app.infra.rewrite import header_edits, rewrite
from app.infra.validate import Inspector
from app.infra.word import Word


def selected(f: dict) -> list[dict]:
    """Получает только разрешённые фрагменты текущего выбора."""
    return [e for i in f["issues"] if i["selected"] and i["can_apply"] for e in i["edits"]]


def geometry(doc: Word, printout: Printout, v: dict) -> list[dict]:
    """Проверяет поля секций и фактические границы относительно рисунков шапки."""
    issues = []
    margins = next((r for r in v["rules"] if r["key"] == "margins"), None)
    for i, sect in enumerate(doc.sections, 1):
        m = [round(x * 25.4 / 1440, 2) for x in sect["margins"]]
        if (
            margins
            and m
            and any(
                abs(x - y) > margins["tolerance"] for x, y in zip(m, margins["expected"], strict=True)
            )
        ):
            issues.append(
                manual(
                    {"description": f"Раздел {i}"},
                    "Поля страницы",
                    f"Поля в мм {m} → {margins['expected']}",
                    "formatting",
                )
            )
    starts = printout.positions(doc.blocks)
    previous = None
    for b in doc.blocks:
        if b["id"] not in starts or "document" not in b["id"] or b["context"]:
            continue
        pos = starts[b["id"]]
        rows = printout.lines[pos : pos + len(normalized(b["text"]))]
        if not rows:
            continue
        touched = set()
        clipped = False
        for page, _, (left, top, width, height) in rows:
            g = printout.geometry[page - 1]
            clipped |= (
                min(left, 1 - left - width) * g["width"] < 0.2
                or min(top, 1 - top - height) * g["height"] < 0.2
            )
            for x, y, w, h in g["images"]:
                if h > 0.5 or top + height <= y or top >= y + h or left + width <= x or left >= x + w:
                    continue
                if y < 0.15:
                    touched.add("шапки")
                if y + h > 0.85:
                    touched.add("подвала")
        for zone in sorted(touched):
            issues.append(
                manual(
                    b,
                    "Границы " + zone,
                    "Возможное пересечение текста с графикой " + zone,
                    "formatting",
                )
            )
        if clipped:
            issues.append(manual(b, "Границы листа", "Сверьте выход текста за границу", "formatting"))
        if (
            previous
            and previous[1] != rows[0][0]
            and (previous[0]["fmt"].get("keepNext") or role(previous[0]) == "greeting")
        ):
            issues.append(
                manual(
                    previous[0],
                    "Отрыв блока",
                    "Сверьте перенос связанного абзаца на другой лист",
                    "formatting",
                )
            )
        if rows[0][0] != rows[-1][0] and b["fmt"].get("keepLines"):
            issues.append(
                manual(
                    b, "Отрыв строк", "Абзац с запретом разрыва разделён между страницами", "formatting"
                )
            )
        previous = (b, rows[-1][0])
    return issues


class Engine(Inspector):
    """Формирует печатные виды только из проверенной исходной версии."""

    def __init__(self, cfg: Settings, files: Files, proof: Proofreader):
        """Получает выбранный режим корректора и общее хранилище."""
        super().__init__(cfg)
        self.files = files
        self.proof = proof

    def snapshot(self, f: dict, printout: Printout, blocks: list[dict], after: bool) -> dict:
        """Кэширует страницы и карту вместе под отпечатком состояния."""
        from json import dumps

        version = canonical(
            [
                f["sha256"],
                f.get("template_version_id"),
                f.get("rule_id"),
                selected(f) if after else [],
                digest(printout.source),
            ]
        )
        root = f["root"] + "/previews/" + version
        locations = printout.locate(blocks, f["issues"], after)
        pages = []
        for i, (w, h, png) in enumerate(printout.pages, 1):
            key = root + f"/{i}.png"
            self.files.put(key, png)
            pages.append(dict(width=w, height=h, key=key))
        self.files.put(root + "/map.json", dumps(locations, sort_keys=True).encode())
        return dict(
            pages=pages, locations=locations, fonts=sorted(printout.fonts), geometry=printout.geometry
        )

    def match(
        self,
        doc: Word | None,
        meta: dict,
        card: dict,
        f: dict,
        versions: list[dict],
        view: Printout,
        notes: list,
    ) -> list[dict]:
        """Независимо выбирает применимый бланк. Неразмеченные вложения остаются внешними."""
        features = doc.fingerprint() if doc else {}
        b = doc.blocks if doc else view.blocks
        v, basis = detect(
            versions, features, meta, card.get("sender", "") if f["main"] else "", f.get("explicit", "")
        )
        f["basis"] = basis
        if meta.get("external_form") or (not f["main"] and not v):
            f["basis"] = "Внешняя форма. Оформление письма не применяется"
            return []
        issues = requisites(b, card, v)
        if not v:
            notes.append(basis)
            issues.append(manual({"description": "Бланк"}, "Выбор бланка", basis))
            return issues
        f.update(
            template_code=v["code"],
            template_version_id=v["id"],
            org=v["name"],
            rule_id=v["rule_id"],
            template_key=v["key"],
            template_sha=v["sha256"],
            rules=v["rules"],
        )
        if any(r["status"] == "disputed" for r in v["rules"]):
            notes.append("Есть спорные правила оформления")
        if not doc:
            notes.append("Проверка оформления ограничена печатным видом")
            return issues
        issues.extend(formatting(b, v, card.get("is_court")))
        issues.extend(geometry(doc, view, v))
        for note in notes:
            if "номер справа внизу" in note:
                page = int(note.split()[1].rstrip("."))
                issues.append(
                    manual(
                        {"description": f"Страница {page}", "page": page},
                        "Нумерация",
                        note,
                        "formatting",
                    )
                )
        if v["features"]["media"]:
            notes.append("Ориентир в графике шапки требует калибровки Word")
        if (
            features["media"] != v["features"]["media"]
            or features["headers"] != v["features"]["headers"]
        ):
            auto, _ = detect(versions, features, {}, "")
            target = Word(self.files.read(v["key"], v["sha256"]), self.limit)
            edits = (
                header_edits(doc, target, auto["features"])
                if auto and f.get("explicit") and not f["readonly"]
                else []
            )
            block = next(
                (block for block in b if edits and block["id"] == edits[0]["block"]),
                {"description": "Шапка отправителя"},
            )
            item = issue(
                "requisites",
                "Бланк отправителя",
                block,
                0,
                len(block.get("text", "")),
                f"Шапка → {v['name']}",
                edit=edits[0] if edits else None,
                reason="Проверьте реквизиты отправителя. Нет безопасной привязки",
            )
            item["edits"] = edits
            issues.append(item)
        return issues

    @timed
    def analyze(self, c: dict, f: dict, data: bytes, versions: list[dict], remaining: int) -> dict:
        """Выполняет независимые проверки и фиксирует точную причину неполного покрытия."""
        ext = f["ext"]
        doc = Word(data, self.limit) if ext == "docx" else None
        view = Printout(data, ext, self.cfg, remaining)
        f["pages"] = len(view.pages)
        blocks = doc.blocks if doc else view.blocks
        f["readonly"] = bool(
            f["signed"] or not doc or doc.protected or doc.signed or f.get("signature_detected")
        )
        notes = view.limits(blocks)
        if doc:
            notes += doc.notes
        if ext == "doc":
            notes.append("DOC доступен только в печатном виде")
        if f["signed"] or f.get("signature_detected"):
            notes.append("Подписанный файл доступен только для чтения")
        if not any(b["text"].strip() for b in blocks):
            f.update(coverage="failed", reason="Текст не распознан", operations={"text": "failed"})
        else:
            meta = f["input"]
            f["issues"] = self.match(doc, meta, c["card"], f, versions, view, notes)
            f["evidence"] = "\n".join(b["text"] for b in blocks)[:20000]
            if f["main"]:
                f["attachment_blocks"] = [
                    {k: b[k] for k in ("id", "paragraph", "text")}
                    for b in blocks
                    if "приложени" in b["text"].lower()
                ]
            try:
                items, errors = self.proof.suggest(
                    [
                        b
                        for b in blocks
                        if b["text"].strip() and not ("header" in b["id"] or "footer" in b["id"])
                    ]
                )
                by_id = {b["id"]: b for b in blocks}
                for item in items:
                    block = by_id[item["location"]["block_id"]]
                    if block.get("ocr"):
                        item["source"] = "ocr"
                    if role(block) not in {"body", "note"} and item["can_apply"]:
                        item.update(
                            selected=False, can_apply=False, edits=[], reason="Сверьте реквизит вручную"
                        )
                f["issues"] += items
            except Exception:
                errors = ["Корректор вернул некорректный ответ"]
            notes += errors
            if f["readonly"]:
                for i in f["issues"]:
                    i.update(
                        selected=False,
                        can_apply=False,
                        edits=[],
                        reason=i.get("reason", "Файл только для чтения"),
                    )
            f["operations"] = dict(
                text="partial" if errors else "full",
                formatting="XML" if doc and f.get("org") else "не применяется",
                render="partial" if notes else "full",
                ocr=any(b.get("ocr") for b in blocks),
                proof="Демо · без ИИ" if self.cfg.mode == "local" else self.cfg.shared_vlm_model,
            )
            f.update(coverage="partial" if notes else "full", reason=". ".join(dict.fromkeys(notes)))
        f["before"] = self.snapshot(f, view, blocks, False)
        for i in f["issues"]:
            i["location"].update(f["before"]["locations"].get(i["issue_id"], {}))
        f["after"] = f["before"]
        if selected(f):
            try:
                f.update(self.render(f, data))
            except Exception:
                f.update(
                    coverage="partial",
                    reason="Не удалось безопасно собрать предпросмотр. " + f["reason"],
                )
                for i in f["issues"]:
                    if i["can_apply"]:
                        i.update(
                            selected=False,
                            can_apply=False,
                            edits=[],
                            reason="Не прошла контрольная печать",
                        )
        return f

    def render(self, f: dict, data: bytes, save: bool = False) -> dict:
        """Печатает заново после любых изменений. Результат создаётся только при save."""
        edits = selected(f)
        if not edits:
            require(not save, "Нет исправлений")
            return {"after": f["before"]}
        require(
            not f["readonly"]
            and f["ext"] == "docx"
            and not f["signed"]
            and digest(data) == f["sha256"],
            "Запись запрещена",
        )
        cache = canonical([f["sha256"], f.get("rule_id"), edits])
        if not save and cache in f.get("cache", {}):
            return dict(after=f["cache"][cache])
        target = None
        if any(e["key"] in ("header", "image") for e in edits):
            target = Word(self.files.read(f["template_key"], f["template_sha"]), self.limit)
        output, new = rewrite(Word(data, self.limit), edits, self.limit, target)
        printed = Printout(output, "docx", self.cfg, self.cfg.max_pages)
        require(printed.content, "Пустой результат печати")
        for e in edits:
            if e["key"] == "text" and e["value"] not in printed.content:
                raise Problem("Текст не подтверждён печатью")
        if save:
            sha = digest(output)
            key = f["root"] + "/results/" + cache + "/" + sha + ".docx"
            self.files.put(key, output)
            self.files.read(key, sha)
            return dict(
                result_key=key,
                result_sha256=sha,
                result_state="ready",
                change_summary=" · ".join(
                    dict.fromkeys(
                        i["title"] + " — " + i["suggestion"] for i in f["issues"] if i["selected"]
                    )
                )[:1000],
            )
        snap = self.snapshot(f, printed, new.blocks, True)
        entries = dict(list(f.get("cache", {}).items())[-3:])
        entries[cache] = deepcopy(snap)
        return dict(after=snap, cache=entries)
