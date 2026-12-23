# app/domain/text.py
"""Точечная корректура. Для записи разрешены только распознанные безопасные замены."""

import re

from app.domain.core import require, uid

# Даже при корректном JSON от модели замена вне словаря остаётся рекомендацией.
SAFE = {
    "соответсвии": "соответствии",
    "соотвествии": "соответствии",
    "соглосование": "согласование",
    "направляемм": "направляем",
    "приложениии": "приложении",
    "пожалуста": "пожалуйста",
    "договру": "договору",
    "полученны": "получены",
    "обращатся": "обращаться",
    "предостовить": "предоставить",
    "письммо": "письмо",
}
GUARD = re.compile(
    r"\b(?:не|нет|ни|без|нельзя|обязан\w*|гарантир\w*|срок\w*|долж\w*|сумм\w*|штраф\w*|руб\w*|до|после)\b|[\d@№%$€₽]",
    re.I,
)


def allowed(text: str, a: int, b: int, new: str) -> bool:
    """Отсекает части идентификаторов, отрицания, числа, ФИО и произвольное перефразирование."""
    old = text[a:b]
    if not 0 <= a < b <= len(text) or not old or old != old.lower() or SAFE.get(old) != new:
        return False
    if GUARD.search(old + " " + new):
        return False
    return (not a or text[a - 1] in " \t\n(«") and (b == len(text) or text[b] in " \n\t,.;:!?)»")


def issue(
    kind: str,
    title: str,
    b: dict,
    start: int,
    end: int,
    suggestion: str,
    *,
    edit: dict | None = None,
    source: str = "rules",
    reason: str = "",
    actual: str = "",
    expected: str = "",
) -> dict:
    """Создаёт один адресуемый фрагмент, ручной режим всегда без выбора."""
    loc = dict(description=b.get("description", f"Абзац {b.get('paragraph', 1)}"))
    if b.get("id"):
        loc.update(block_id=b["id"], paragraph=b["paragraph"], start=start, end=end)
    if b.get("page"):
        loc["page"] = b["page"]
    record = dict(
        issue_id=uid(),
        kind=kind,
        title=title,
        source=source,
        location=loc,
        fragment=b.get("text", "")[start:end][:400],
        suggestion=suggestion,
        actual=actual,
        expected=expected,
        can_apply=bool(edit),
        selected=bool(edit),
        decision="undecided",
        applied=False,
        edits=[edit] if edit else [],
    )
    if not edit:
        record["reason"] = reason or "Проверить вручную"
    return record


def editable(block: dict, start: int, end: int) -> bool:
    """Все затронутые символы должны лежать вне полей, ссылок и защищённых областей."""
    return bool(block.get("spans")) and not any(
        s["locked"] and s["start"] < end and s["end"] > start for s in block["spans"]
    )


def suggestions(blocks: list[dict], items: list[dict]) -> list[dict]:
    """Сначала валидирует весь ответ. Пересекающиеся и неоднозначные фрагменты не применяет."""
    lookup = {b["id"]: b for b in blocks}
    out = []
    seen = {}
    for item in items:
        b = lookup.get(item["id"])
        a, z = item["start"], item["end"]
        require(
            b
            and type(a) is int
            and type(z) is int
            and 0 <= a < z <= len(b["text"])
            and b["text"][a:z] == item["old"]
            and item["old"] != item["new"],
            "Некорректная привязка предложения",
        )
        ranges = seen.setdefault(b["id"], [])
        require(not any(a < y and z > x for x, y in ranges), "Пересечение предложений")
        ranges.append((a, z))
        edit = None
        if editable(b, a, z) and allowed(b["text"], a, z, item["new"]) and item["kind"] != "Стиль":
            edit = dict(key="text", block=b["id"], old=item["old"], value=item["new"], start=a, end=z)
        out.append(
            issue(
                "text",
                item["kind"],
                b,
                a,
                z,
                item["new"],
                edit=edit,
                source=item.get("source", "ai"),
                reason="Требуется проверка смысла или защищённого участка",
            )
        )
    return out


class Demo:
    """Детерминированный корректор для локального режима и контролируемых дефектов."""

    def suggest(self, blocks: list[dict]) -> tuple[list[dict], list[str]]:
        """Ищет слова по видимому тексту, в том числе разделённые между runs."""
        result = []
        for b in blocks:
            for m in re.finditer(r"\b(?:" + "|".join(SAFE) + r")\b", b["text"]):
                result.append(
                    dict(
                        id=b["id"],
                        start=m.start(),
                        end=m.end(),
                        old=m.group(),
                        new=SAFE[m.group()],
                        kind="Орфография",
                        source="rules",
                    )
                )
        return suggestions(blocks, result), []
