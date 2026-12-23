# app/infra/importer.py
"""Чтение оригиналов только из двух каталогов АХО или закрытого входящего обмена."""

import json
from pathlib import Path

from app.application.catalog import Catalog
from app.domain.core import digest, require
from app.domain.profiles import identify, rules
from app.infra.printing import font_faces


def inventory(catalog: Catalog, root: Path, write: bool = False) -> dict:
    """Рекурсивный обход. В консоли только счётчики, полные измерения в приватном отчёте."""
    rows = []
    links = {}
    faces = font_faces()
    fonts = {
        key: bool(face and not face.startswith(("WineTahoma", "Carlito")))
        for key, face in faces.items()
    }
    for folder in ("Бланки", "Шаблоны писем из 1с"):
        for p in sorted((root / folder).rglob("*")):
            if p.name.startswith("~") or p.suffix.lower() != ".docx" or not p.is_file():
                continue
            require(
                p.resolve().is_relative_to(root.resolve()) and not p.is_symlink(),
                "Недопустимый источник",
            )
            raw = p.read_bytes()
            info = catalog.documents.inspect(raw, "docx")
            directory = info.pop("directory")
            links.update(directory)
            info.update(
                kind="Справочник" if directory else "Бланк", checks=["Структура DOCX", "Связи 1С"]
            )
            rows.append((p, info))
    profiles = set()
    missing = set()
    new = 0
    docs = []
    for p, r in rows:
        path = p.relative_to(root).as_posix()
        r.update(source=path, bytes=p.stat().st_size)
        if not r["features"]["fields"] and r["kind"] == "Справочник":
            r.update(discrepancies=r["limitations"])
            continue
        code, _, profile, ref = identify(r["features"], p.stem, links)
        profiles.add(code)
        if not ref:
            missing.add(code)
        r.update(profile=profile, linked=bool(ref), rules=rules(profile, r["features"]))
        r["checks"].extend(["Текст", "Реквизиты", "Печать", "Поля Word"])
        r["checks"].extend(sorted({x["key"] for x in r["rules"] if x["status"] != "disputed"}))
        r["discrepancies"] = r["limitations"] + [
            f"{rule['scope']} · {rule['key']} · требуется подтверждение"
            for rule in r["rules"]
            if rule["status"] == "disputed"
        ]
        if not ref:
            r["discrepancies"].append("Нет привязки 1С")
        if not profile:
            r["discrepancies"].append("Неизвестный профиль")
        docs.append(r)
        if write:
            new += int(catalog.add(p.read_bytes(), path, links)[1])
    summary = dict(
        documents=len(rows),
        variants=len(docs),
        profiles=len(profiles),
        links=len(links),
        unlinked=len(missing),
        unlinked_files=sum(not d["linked"] for d in docs),
        new=new,
    )
    dest = Path(".tmp/reports/inventory.json")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        json.dumps(
            dict(summary=summary, fonts=fonts, font_faces=faces, files=[r for _, r in rows]),
            ensure_ascii=False,
            indent=2,
        ),
        "utf-8",
    )
    return summary


def manifests(catalog: Catalog, root: Path) -> int:
    """Принимает только завершённые манифесты с подтверждённой контрольной суммой."""
    new = 0
    for p in root.glob("*.json"):
        require(not p.is_symlink() and p.stat().st_size <= 65536, "Неверный манифест")
        item = json.loads(p.read_bytes())
        required = {"template_code", "source_ref", "source_version", "sha256", "filename"}
        require(
            set(item) == required
            and all(isinstance(s, str) and 0 < len(s) <= 512 for s in item.values()),
            "Неверные поля обмена",
        )
        name = item["filename"]
        path = root / name
        require(
            path.name == name
            and path.suffix.lower() == ".docx"
            and path.resolve().parent == root.resolve()
            and not path.is_symlink(),
            "Неверный путь обмена",
        )
        raw = path.read_bytes()
        require(digest(raw) == item["sha256"], "Контрольная сумма манифеста не совпала")
        new += int(
            catalog.add(
                raw,
                "inbox/" + name,
                code=item["template_code"],
                ref=item["source_ref"],
                external=item["source_version"],
            )[1]
        )
    return new
