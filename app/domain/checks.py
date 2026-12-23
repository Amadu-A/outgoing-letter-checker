# app/domain/checks.py
"""Проверки реквизитов, приложений и оформления без зависимости от конвертера."""

import re
from datetime import date, datetime
from pathlib import Path

from app.domain.profiles import LABELS, norm
from app.domain.text import editable, issue

PHONE = re.compile(r"\+7 \(\d{3}\) \d{3}-\d{2}-\d{2}")
INITIALS = re.compile(r"([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ])\.\s*([А-ЯЁ])\.")
DATE = re.compile(r"(?<!\d)[«\"]?\d{1,2}[./-]\d{1,2}[./-]\d{4}[»\"]?(?:\s*г\.)?")


def role(b: dict) -> str:
    """Распознаёт смысловой блок по именам полей и локальному контексту."""
    text = b["text"].strip()
    fields = " ".join(b.get("fields", [])).lower()
    if "header" in b["id"] or "footer" in b["id"]:
        return "header"
    if re.search("обращение|иополучателя", fields) or re.match("Уважаем|Добрый день", text, re.I):
        return "greeting"
    if re.search("подписанта|подпи_", fields) or re.match(
        r"(генеральный )?директор\b.*[А-ЯЁ]\.", text, re.I
    ):
        return "signature"
    if re.search("ответств|телефон|создал|ответ_", fields) or re.match(
        r"(исп[.:]|исполнитель|тел[.:])", text, re.I
    ):
        return "executor"
    if re.search("номер|дата", fields) or re.match(r"Исх\.|№", text):
        return "number"
    if (
        re.search("получател|контр_", fields)
        or INITIALS.search(text)
        or re.match(r"^(г\. |ООО|АО |ИП |Генеральному|Директору)", text)
    ):
        return "recipient"
    if text.lower().startswith("примечани"):
        return "note"
    if text.lower().startswith("приложени"):
        return "attachments"
    return "body"


def display(k: str, val: object) -> str:
    """Человекочитаемые значения с единицами Word."""
    if k in ("first", "left"):
        return f"{val * 2.54 / 1440:.2f} см".replace(".", ",")
    if k == "size":
        return f"{val:g} пт"
    if k == "line":
        return f"{val / 240:g}"
    if type(val) is bool:
        return "Да" if val else "Нет"
    return {"both": "По ширине", "center": "По центру", "left": "Слева", "right": "Справа"}.get(
        str(val), str(val)
    )


def manual(b: dict, title: str, why: str, kind: str = "requisites", m: re.Match | None = None) -> dict:
    """Адресует ручное замечание точно либо называет блок без фиктивной страницы."""
    a, z = m.span() if m else (0, len(b.get("text", "")))
    return issue(kind, title, b, a, z, why, reason=why)


def formatting(blocks: list[dict], v: dict, court: bool | None) -> list[dict]:
    """Проверяет абзацы и каждый текстовый run с собственным каскадом свойств."""
    out = []
    numbered = []
    for b in blocks:
        text = b["text"]
        scope = role(b)
        if not text.strip() or scope == "header":
            continue
        if re.match(r"^\s*(?:\d+[.)]|[•–—-])\s+", text) and not b["fmt"].get("list"):
            numbered.append(b)
        if re.search(r"\[[^]]+\]|<[^>]+>|_{3,}|^\s*тест\s*$", text, re.I):
            continue
        for r in v["rules"]:
            if r["scope"] != scope or r["status"] != "confirmed":
                continue
            entries = (
                [(r["key"], r["expected"])]
                if r["key"] != "start"
                else list(zip(("left", "first"), r["expected"], strict=True))
            )
            for k, expected in entries:
                by_run = k in ("font", "size", "b", "u", "i")
                seen = set()
                for j, s in enumerate(b["spans"] if by_run else [b]):
                    a, z = (s["start"], s["end"]) if by_run else (0, len(text))
                    if not text[a:z].strip():
                        continue
                    actual = s["fmt"].get(k)
                    if (
                        actual is None
                        or actual == expected
                        and (k != "line" or s["fmt"].get("lineRule") == "auto")
                    ):
                        continue
                    if (
                        k in ("first", "left", "line")
                        and abs(actual - expected) <= r["tolerance"]
                        and (k != "line" or s["fmt"].get("lineRule") == "auto")
                    ):
                        continue
                    if k in ("first", "left") and (b["fmt"].get("list") or "\t" in text):
                        continue
                    edit = dict(block=b["id"], key=k, value=expected)
                    if by_run:
                        if s.get("run") in seen:
                            continue
                        seen.add(s.get("run"))
                        edit["span"] = j
                    safe = (
                        editable(b, a, z)
                        and not b["context"]
                        and court is False
                        and k != "u"
                        and not any(
                            x.get("locked") and x.get("run") == s.get("run")
                            for x in b["spans"]
                            if by_run
                        )
                    )
                    fact = display(k, actual)
                    aim = display(k, expected)
                    relative = (
                        " от края ячейки" if k in ("first", "left") and "tc" in b["context"] else ""
                    )
                    item = issue(
                        "formatting",
                        "Оформление",
                        b,
                        a,
                        z,
                        f"{LABELS[k]}{relative} · {fact} → {aim}",
                        actual=fact,
                        expected=aim,
                        edit=edit if safe else None,
                        reason="Проверьте исключение или защищённую область",
                    )
                    item.update(
                        property=k,
                        unit=r["unit"],
                        fact_source=s["origin"].get(k),
                        rule_source=r["source"],
                    )
                    out.append(item)
    if len(numbered) > 1:
        out.extend(
            manual(b, "Список", "Проверьте штатную нумерацию и маркеры Word", "formatting")
            for b in numbered
        )
    return out


def person(text: str) -> tuple[str, str]:
    """Извлекает фамилию и обе инициали с учётом дательного падежа."""
    m = INITIALS.search(text)
    if m:
        last, a, b = m.groups()
    else:
        m = re.search(r"([А-ЯЁ])\.\s*([А-ЯЁ])\.\s*([А-ЯЁ][а-яё-]+)", text)
        if m:
            a, b, last = m.groups()
        else:
            words = re.findall(r"\b[А-ЯЁ][а-яё-]+", text)
            if len(words) < 3:
                return "", ""
            last, a, b = words[-3], words[-2][0], words[-1][0]
    last = last.lower().replace("ё", "е")
    last = re.sub(r"(ов|ев|ин)у$", r"\1", last)
    last = re.sub(r"(ов|ев|ин)ой$", r"\1а", last)
    last = re.sub(r"скому$", "ский", last)
    return re.sub(r"ской$", "ская", last), a + b


def same_person(ref: str, actual: str) -> bool:
    """Два полных имени нельзя приравнивать только по первым буквам."""
    if norm(ref) and norm(ref) == norm(actual):
        return True
    if not person(ref)[0] or person(ref) != person(actual):
        return False
    full = r"\b[А-ЯЁ][а-яё-]+\s+([А-ЯЁ][а-яё-]+)\s+([А-ЯЁ][а-яё-]+)\b"
    a, b = re.search(full, ref), re.search(full, actual)
    return not (a and b) or a.groups() == b.groups()


def requisites(blocks: list[dict], card: dict, v: dict | None) -> list[dict]:
    """Сверяет только известные значения, не меняет ни одно из них."""
    out = []
    content = "\n".join(b["text"] for b in blocks)
    common = {"description": "Реквизиты карточки"}
    if card.get("is_court") is not False:
        out.append(
            manual(
                common,
                "Вид письма",
                "Сверьте судебные исключения, судью, номер дела и дату"
                if card.get("is_court")
                else "Не указан вид письма",
            )
        )
    if v and card.get("sender") and norm(card["sender"]) not in [norm(x) for x in v["aliases"]]:
        out.append(manual(common, "Отправитель", "Организация в карточке отличается от бланка"))
    for key, label in (
        ("recipient", "Получатель"),
        ("number", "Номер"),
        ("executor_phone", "Телефон"),
        ("sender", "Отправитель"),
    ):
        val = card.get(key)
        if key == "sender" and v:
            continue
        if val and (
            norm(val) not in norm(content) or key == "executor_phone" and not PHONE.fullmatch(val)
        ):
            out.append(manual(common, label, "Сверьте значение карточки с документом · " + val))
    for key, scope, label in (
        ("addressee", "recipient", "Адресат"),
        ("signatory", "signature", "Подписант"),
        ("executor", "executor", "Исполнитель"),
    ):
        ref = card.get(key)
        matches = [b for b in blocks if role(b) == scope and b["text"].strip()]
        if ref:
            exact = [b for b in matches if same_person(ref, b["text"])]
            if len(exact) != 1:
                b = next((x for x in matches if INITIALS.search(x["text"])), common)
                out.append(
                    manual(
                        b,
                        "Реквизиты",
                        label + " в карточке · " + ref + " — нет однозначного совпадения",
                        m=INITIALS.search(b.get("text", "")),
                    )
                )
        if scope == "executor" and matches:
            body = " ".join(b["text"] for b in matches)
            if not re.search(
                r"\b[А-ЯЁ][а-яё-]+ [А-ЯЁ][а-яё-]+ [А-ЯЁ][а-яё-]+\b", body
            ) or not PHONE.search(body):
                out.append(
                    manual(
                        matches[0], "Исполнитель", "Нужны полное ФИО и телефон вида +7 (000) 000-00-00"
                    )
                )
        if (
            scope == "signature"
            and matches
            and not any(re.search(r"[А-ЯЁ]\. [А-ЯЁ]\. [А-ЯЁ][а-яё-]+", b["text"]) for b in matches)
        ):
            out.append(
                manual(
                    matches[-1],
                    "Подписант",
                    "Проверьте именительный падеж и инициалы с пробелами перед фамилией",
                )
            )
        if scope == "recipient" and matches and card.get("is_court") is False:
            dest = " ".join(b["text"] for b in matches)
            if not INITIALS.search(dest) or not re.search(r"(?:ру|лю|му|ку|цу|ой)\s", dest):
                out.append(
                    manual(
                        matches[0],
                        "Порядок адресата",
                        "Проверьте город и организацию, затем должность и фамилию в дательном падеже, инициалы после фамилии",
                    )
                )
    found_date = False
    for b in blocks:
        if role(b) != "number":
            continue
        for m in DATE.finditer(b["text"]):
            found_date = True
            try:
                dt = datetime.strptime(m.group(), "%d.%m.%Y").date()
                ok = dt.strftime("%d.%m.%Y") == m.group() and all(
                    dt == date.fromisoformat(card[k]) for k in ("date", "approval_date") if card.get(k)
                )
            except ValueError:
                ok = False
            if not ok:
                out.append(manual(b, "Дата", "Сверьте дату утверждения и формат ДД.ММ.ГГГГ", m=m))
    if card.get("date") and not found_date:
        out.append(manual(common, "Дата", "В карточке есть дата, в реквизитах письма она не найдена"))
    return out


def attachments(blocks: list[dict], card: dict, files: list[dict]) -> tuple[list[dict], list[str]]:
    """Сравнивает имя, текст, даты и номера. Имя само по себе не подтверждает приложение."""
    out = []
    matched = []
    names = [(n, {}) for n in card.get("attachments", [])]
    for b in blocks:
        m = re.search(r"приложени[ея]\s*[:№]\s*(.+?)(?:\s+на\s+\d+\s*л\.?|$)", b["text"], re.I)
        if m:
            names.append((m.group(1).strip(" ."), b))
    for name, b in names:
        tokens = set(re.findall(r"\d{2}\.\d{2}\.\d{4}|\d+|[а-яёa-z-]{3,}", name.lower()))
        found = []
        for f in files:
            text = f.get("evidence", "").lower()
            filename = Path(f["name"]).stem.lower()
            if (
                tokens
                and all(re.search(r"(?<!\w)" + re.escape(t) + r"(?!\w)", text) for t in tokens)
                and any(t in filename for t in tokens)
            ):
                found.append(f)
        if len(found) == 1:
            matched.append(name + " → " + found[0]["name"])
        else:
            out.append(
                manual(
                    b or {"description": "Перечень приложений"},
                    "Приложения",
                    "Не подтверждено именем и содержимым · " + name,
                    "attachments",
                )
            )
    return out, matched
