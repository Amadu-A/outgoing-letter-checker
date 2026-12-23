# app/domain/profiles.py
"""Версионируемые нормы описи. Доказательства распознавания отделены от правил исправления."""

import re

from app.domain.core import require, uid

# Код, поля в сантиметрах, отступы основной строки в сантиметрах, обращение.
NORMS = {
    "ВМСК": ((1.5, 2, 2, 2), (3.5, 1), "left"),
    "НТ": ((1.5, 2.75, 2, 2), (1.25, 0.75), "center"),
    "ПКБО": ((1.5, 1.5, 4.75, 2), (0.25, 1), "left"),
    "ИПП": ((3, 1.5, 2, 2), (0.25, 0), "center"),
    "ИПК": ((2.75, 1.5, 2.71, 2), (0, 1.25), "center"),
    "Векнер": ((0, 1.75, 2, 2), (4.445, 0.953), None),
    "Энерстер": ((1.5, 1.5, 2, 2), (2, 1.25), None),
    "ЗНТ": ((1.75, 1.5, 1.51, 2), None, "center"),
    "ИП": ((2.75, 2, 2.72, 2), None, None),
    "ЛФ Контур": ((1.5, 1.25, 2, 2), (0.25, 2.5), None),
    "ЛФ Контур C": ((1.5, 1.5, 2.09, 2), (0.25, 2.5), None),
    "DEMO-1": ((), (1.25, 0.75), "center"),
    "DEMO-2": ((), (0.25, 1), "left"),
}
LABELS = {
    "font": "Гарнитура",
    "size": "Кегль",
    "first": "Первая строка",
    "left": "Отступ слева",
    "align": "Выравнивание",
    "line": "Интервал",
    "b": "Полужирный",
    "u": "Подчёркивание",
    "i": "Курсив",
    "margins": "Поля страницы",
    "start": "Начало текста",
}
UNITS = {
    "size": "пт",
    "first": "twips",
    "left": "twips",
    "start": "twips",
    "line": "1/240 строки",
    "margins": "мм",
}


def norm(s: str) -> str:
    """Сводит варианты кавычек, регистра и формы собственности для сопоставления."""
    return re.sub(
        r"[^а-яa-z0-9]",
        "",
        re.sub(
            r"\b(ооо|ао|пао|общество с ограниченной ответственностью)\b",
            "",
            s.lower().replace("ё", "е"),
        ),
    )


def twips(cm: float) -> int:
    """Округляет длину в сантиметрах один раз на границе Word."""
    return round(cm * 1440 / 2.54)


def identify(features: dict, stem: str, links: dict) -> tuple[str, str, str, str | None]:
    """Связывает исходную поставку по сочетанию макета, полей и алиаса из справочника."""
    alias = re.sub(r"^(бланк\s+)?исходяще(го|е)\s+письм[оа]\s*", "", stem.strip(), flags=re.I)
    alias = " ".join(alias.split())
    known = next((x for x in links if norm(x) == norm(alias)), None)
    margins = features["margins"]
    candidates = [
        code
        for code, (mm, _, _) in NORMS.items()
        if mm
        and len(margins) == 4
        and all(abs(v - twips(n)) <= 5 for v, n in zip(margins, mm, strict=True))
    ]
    if len(candidates) != 1 or not features["media"] or len(features["fields"]) < 5:
        return alias, alias, "", None
    profile = candidates[0]
    code = profile.removesuffix(" C")
    if profile == "ИП":
        alias = " ".join(alias.split()[:2])
        code = alias
    if profile.startswith("ЛФ"):
        alias = code
    if not known and profile != "ИП" and not profile.startswith("ЛФ"):
        return alias, alias, "", None
    return code, known or alias, profile, links.get(known)


def rules(profile: str, features: dict) -> list[dict]:
    """Сохраняет ожидаемое значение, единицы, допуск и противоречия без их автоприменения."""
    if profile not in NORMS:
        return []
    margins, ind, greeting = NORMS[profile]
    arial = profile in ("ПКБО", "DEMO-2")
    output = []

    def add(
        scope: str, key: str, val: object, variants: list | None = None, source: str = "ТЗ"
    ) -> None:
        """Привязывает норму к смысловому блоку и версии источника."""
        output.append(
            dict(
                scope=scope,
                key=key,
                expected=val,
                unit=UNITS.get(key, ""),
                tolerance=3 if key in ("first", "left", "line") else 0.15 if key == "margins" else 0,
                source=source,
                block=scope,
                status="disputed" if variants else "confirmed",
                variants=variants or [],
            )
        )

    if margins:
        add("page", "margins", [round(n * 10, 2) for n in margins], source="Опись / XML")
    for scope in ("body", "executor", "greeting", "signature"):
        if (
            profile == "ИП"
            and scope == "executor"
            and not any(f.startswith("Ответ") for f in features["fields"])
        ):
            continue
        add(scope, "font", "Arial" if arial else "Tahoma")
        add(scope, "size", (10 if arial else 8) if scope == "executor" else (12 if arial else 10))
    if ind:
        for key, cm in zip(("left", "first"), ind, strict=True):
            add("body", key, twips(cm))
    if profile == "ЗНТ":
        add(
            "body", "start", None, [[567, 567], [851, 425], [0, twips(1.5)]], "XML и предварительное ТЗ"
        )
    if profile == "ИП":
        add("body", "start", None, [[-426, 568], [0, 0]], "XML заполнителя, требуется образец")
    if profile.startswith("ЛФ"):
        for r in output:
            if r["scope"] == "executor" and r["key"] == "size":
                r.update(
                    status="disputed",
                    expected=10 if profile.endswith(" C") else 8,
                    variants=[8, 10],
                    source="XML A и C",
                )
        add("greeting", "align", None, ["center", "left"], "XML A и C")
        add("greeting", "left", None, [0, 4111], "XML A и C")
    if greeting:
        add("greeting", "align", greeting)
    if profile == "ПКБО":
        add("greeting", "first", twips(1.25))
        add("signature", "b", False)
    add("greeting", "b", profile not in ("ИПП", "ИПК"))
    if profile in ("ВМСК", "DEMO-1", "DEMO-2", "НТ"):
        add("body", "align", "both")
        add("body", "line", 240)
    if profile == "ВМСК":
        for scope in ("number", "greeting", "signature", "executor"):
            if scope != "greeting":
                add(scope, "align", "left")
            add(scope, "left", twips(4.5))
        add("note", "i", True)
    add("body", "u", False)
    return output


def resolve(items: list[dict], idx: int, choice: int) -> None:
    """Разрешает только один из зафиксированных источниками вариантов."""
    require(0 <= idx < len(items), "Неизвестное правило")
    r = items[idx]
    require(r["status"] == "disputed" and 0 <= choice < len(r["variants"]), "Нет такого варианта")
    r.update(expected=r["variants"][choice], status="confirmed", source="Решение ответственного")


def detect(
    versions: list[dict], features: dict, meta: dict, sender: str, explicit: str = ""
) -> tuple[dict | None, str]:
    """Сначала учитывает явный выбор, затем привязку 1С и независимые признаки файла."""
    ranked = []
    for v in versions:
        if not v["rules"] or v.get("draft"):
            continue
        sig = v["features"]
        media = set(sig["media"]) & set(features.get("media", []))
        score = 3 * len(media)
        reasons = ["рисунок шапки"] if media else []
        if sig["headers"] and sig["headers"] == features.get("headers"):
            score += 6
            reasons.append("текст шапки")
        if sig["margins"] and sig["margins"] == features.get("margins"):
            score += 2
            reasons.append("поля страницы")
        if sig["fields"] and sig["fields"] == features.get("fields"):
            score += 4
            reasons.append("поля 1С")
        if norm(sender) and norm(sender) in [norm(a) for a in v["aliases"]]:
            score += 4
            reasons.append("отправитель")
        if score >= 5 or score == 4 and reasons == ["отправитель"]:
            ranked.append((score, v, ", ".join(reasons)))
    ranked.sort(key=lambda t: -t[0])
    auto = None
    why = "Нет уверенного совпадения. Выберите бланк вручную"
    if ranked:
        best = [row for row in ranked if row[0] == ranked[0][0]]
        if len(best) == 1:
            _, auto, why = best[0]
        else:
            why = "Совпало несколько вариантов. Выберите редакцию вручную"
    if explicit:
        matches = [v for v in versions if v["id"] == explicit and not v.get("draft")]
        require(matches, "Эта редакция недоступна")
        chosen = matches[0]
        basis = "Выбор сотрудника"
    elif meta.get("template_code") or meta.get("template_ref"):
        matches = [
            v
            for v in versions
            if not v.get("draft")
            and v["active"]
            and (not meta.get("template_code") or v["code"] == meta["template_code"])
            and (not meta.get("template_ref") or v.get("ref") == meta["template_ref"])
        ]
        if len(matches) != 1:
            return auto, "Привязка 1С неоднозначна. " + why
        chosen = matches[0]
        basis = "Привязка 1С"
    else:
        return auto, why
    if auto and chosen["id"] != auto["id"]:
        basis += ". Отличается от распознанного бланка"
    return chosen, basis


def version(
    code: str,
    name: str,
    profile: str,
    report: dict,
    source: str,
    ref: str | None = None,
    external_version: str | None = None,
    draft: bool = False,
) -> dict:
    """Готовит новую неизменяемую редакцию с независимым набором правил."""
    require(code.strip() and len(code) <= 128 and 0 < len(name) <= 128, "Укажите организацию и код")
    items = rules(profile, report["features"])
    return dict(
        code=code,
        name=name,
        aliases=list(dict.fromkeys([name, code])),
        id=uid(),
        profile=profile,
        features=report["features"],
        source=source,
        ref=ref,
        source_version=external_version,
        sha256=report["sha256"],
        rules=items,
        draft=draft or not items,
        active=False,
        training=profile.startswith("DEMO"),
    )
