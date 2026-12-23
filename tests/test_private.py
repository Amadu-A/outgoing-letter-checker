# tests/test_private.py
"""Приватная матрица текущей поставки. Содержимое исходников не выводится."""

from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest
from lxml import etree as et

from app.config import Settings
from app.domain.checks import formatting
from app.domain.core import digest
from app.domain.profiles import detect, identify, version
from app.domain.text import Demo
from app.infra.printing import Printout
from app.infra.rewrite import rewrite
from app.infra.word import DOC, W, Word

LIMIT = 200 * 1024**2
ROOT = Path("/sources") if Path("/sources").exists() else Path("data")


def original_files() -> list:
    """Выбирает только два исходных каталога поставки."""
    return [
        p
        for d in ("Бланки", "Шаблоны писем из 1с")
        for p in (ROOT / d).rglob("*.docx")
        if not p.name.startswith("~")
    ]


def fill(doc: Word) -> bytes:
    """Заполняет результаты полей на копии и добавляет три контролируемых дефекта."""
    for b in doc.blocks:
        _, nodes = doc.nodes[b["id"]]
        for s, t in zip(b["spans"], nodes, strict=True):
            if s["field"] and t.tag == W + "t":
                t.text = "Учебный пример"
    body = doc.roots[DOC].find(W + "body")
    for pos, text in enumerate(["Контрольная фраза", "Тест отступа", "В соответсвии с договором"]):
        p = et.Element(W + "p")
        pr = et.SubElement(p, W + "pPr")
        et.SubElement(pr, W + "ind", {W + "firstLine": "777"})
        run = et.SubElement(p, W + "r")
        rpr = et.SubElement(run, W + "rPr")
        et.SubElement(rpr, W + "rFonts", {W + "ascii": "Courier New", W + "hAnsi": "Courier New"})
        et.SubElement(run, W + "t").text = text
        body.insert(pos, p)
    buf = BytesIO()
    with ZipFile(buf, "w", compression=ZIP_DEFLATED) as z:
        for path, raw in doc.parts.items():
            z.writestr(path, et.tostring(doc.roots[DOC]) if path == DOC else raw)
    return buf.getvalue()


@pytest.mark.skipif(not original_files(), reason="Поставка АХО не требуется для CI")
def test_delivery():
    """Проверяет все варианты без имени файла и неизменность всех посторонних частей."""
    pairs = [(p, Word(p.read_bytes(), LIMIT)) for p in original_files()]
    assert len(pairs) == 15
    links = next(w.directory() for _, w in pairs if w.directory())
    assert len(links) == 8
    versions = []
    docs = []
    for path, doc in pairs:
        if doc.directory():
            continue
        code, name, profile, ref = identify(doc.fingerprint(), path.stem, links)
        v = version(code, name, profile, doc.report(), "", ref)
        versions.append(v)
        docs.append((path, doc))
    assert len(versions) == len({v["sha256"] for v in versions}) == 14
    assert len({v["code"] for v in versions}) == 11
    missing = [v["code"] for v in versions if not v["ref"]]
    assert len(missing) == 6 and len(set(missing)) == 3
    for (path, doc), v in zip(docs, versions, strict=True):
        copy = Word(fill(doc), LIMIT)
        match, _ = detect(versions, copy.fingerprint(), {}, "")
        assert match and match["id"] == v["id"]
        issues = formatting(copy.blocks, v, False)
        typo = Demo().suggest(copy.blocks)[0][0]
        edits = [typo["edits"][0]]
        for k, pos in [("font", 0), ("first", 1)]:
            candidates = [
                i for i in issues if i["property"] == k and i["location"]["paragraph"] == pos + 1
            ]
            if k == "first" and v["profile"] in ("ИП", "ЗНТ"):
                assert not candidates
                continue
            assert len(candidates) == 1
            edits += candidates[0]["edits"]
        raw, reopened = rewrite(copy, edits, LIMIT)
        assert "соответствии" in reopened.blocks[2]["text"]
        assert reopened.fingerprint() == copy.fingerprint()
        assert reopened.parts.keys() == copy.parts.keys()
        assert all(reopened.parts[p] == copy.parts[p] for p in copy.parts if p != DOC)
        assert digest(path.read_bytes()) == doc.sha
        if Path("/usr/bin/soffice").exists():
            view = Printout(raw, "docx", Settings(), 10)
            loc = view.locate(reopened.blocks, [typo], True)
            assert loc[typo["issue_id"]]["page"] == 1
