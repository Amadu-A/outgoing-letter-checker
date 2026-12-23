# tests/test_domain.py
"""Регрессии по сохранности документа, семантике и границам архитектуры."""

import ast
import asyncio
import logging
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pymupdf as pdf
import pytest
from PIL import Image

from app.application.jobs import active
from app.application.timing import timed
from app.config import Settings
from app.domain import state
from app.domain.checks import attachments, formatting, requisites, same_person
from app.domain.core import Problem, canonical, digest
from app.domain.profiles import detect, resolve, rules, twips, version
from app.domain.text import Demo, allowed, suggestions
from app.infra.demo import letter
from app.infra.printing import image_pdf
from app.infra.rewrite import header_edits, rewrite
from app.infra.shared import VLM
from app.infra.storage import Storage
from app.infra.validate import Inspector
from app.infra.word import Word

LIMIT = 50 * 1024**2


def test_architecture():
    """В домене и сценариях не должно быть обратных импортов."""
    for layer in ("domain", "application"):
        for p in Path("app", layer).glob("*.py"):
            tree = ast.parse(p.read_text("utf8"))
            for n in ast.walk(tree):
                names = (
                    [n.module or ""]
                    if isinstance(n, ast.ImportFrom)
                    else [i.name for i in n.names]
                    if isinstance(n, ast.Import)
                    else []
                )
                for name in names:
                    assert not name.startswith(
                        (
                            "fastapi",
                            "httpx",
                            "pika",
                            "psycopg",
                            "app.infra",
                            "app.presentation",
                            "app.bootstrap",
                            "sqlalchemy",
                        )
                    )
                    if layer == "domain":
                        assert not name.startswith("app.application")


def test_measurements():
    """Допуски округления Word не порождают замечаний."""
    assert twips(0.75) == 425 and twips(1.25) == 709
    doc = Word(letter(errors=False), LIMIT)
    assert not formatting(doc.blocks, {"rules": rules("DEMO-1", {})}, False)
    assert not requisites(doc.blocks, dict(is_court=False, addressee="Образцов И. С."), None)


def test_full_names():
    """Проверяет падежи, полные имена и фамилии с одинаковой основой."""
    assert same_person("Образцов И. С.", "Образцову И.С.")
    assert same_person("Образцова И. С.", "Образцовой И. С.")
    assert not same_person("Образцова И. С.", "Образцову И. С.")
    assert not same_person("Образцов Илья Сергеевич", "Образцов Иван Семёнович")


def test_cell_indent():
    """Вложенная ячейка даёт локальное значение, перестройка таблиц запрещена."""
    doc = Word(letter(), LIMIT)
    b = next(b for b in doc.blocks if b["text"].startswith("Направляем"))
    b["context"] = ["tc", "tbl", "tc", "tbl"]
    items = formatting([b], {"rules": rules("DEMO-1", {})}, False)
    item = next(i for i in items if i["property"] == "first")
    assert "ячейки" in item["suggestion"] and not item["can_apply"]


def test_point_edit():
    """Второе вхождение в двух runs меняется без подмены первого."""
    raw = letter(repeat=True)
    sha = digest(raw)
    doc = Word(raw, LIMIT)
    fixes, errors = Demo().suggest(doc.blocks)
    assert not errors and len(fixes) == 2
    data, result = rewrite(doc, fixes[1]["edits"], LIMIT)
    texts = " ".join(b["text"] for b in result.blocks)
    assert texts.count("соответсвии") == texts.count("соответствии") == 1
    assert texts.index("соответсвии") < texts.index("соответствии")
    assert digest(raw) == sha != digest(data)
    assert [k for k in doc.parts if result.parts[k] != doc.parts[k]] == ["word/document.xml"]


def test_format_only():
    """Принятие отступа не применяет ни опечатку, ни шрифт."""
    doc = Word(letter(), LIMIT)
    items = formatting(doc.blocks, {"rules": rules("DEMO-1", {})}, False)
    i = next(i for i in items if i["property"] == "first")
    _, out = rewrite(doc, i["edits"], LIMIT)
    assert [b["text"] for b in doc.blocks] == [b["text"] for b in out.blocks]
    b = next(b for b in out.blocks if b["id"] == i["location"]["block_id"])
    assert b["fmt"]["first"] == 425 and b["spans"][0]["fmt"]["font"] == "Arial"


def test_header():
    """Меняется постоянная шапка без изменения адресата и тела."""
    doc = Word(letter(), LIMIT)
    target = Word(letter(2, False), LIMIT)
    edits = header_edits(doc, target, doc.fingerprint())
    _, out = rewrite(doc, edits, LIMIT, target)
    assert out.fingerprint()["headers"] == target.fingerprint()["headers"]
    assert doc.parts["word/document.xml"] == out.parts["word/document.xml"]


def test_detection():
    """Имя файла не участвует в выборе, неоднозначность требует решения."""
    doc = Word(letter(), LIMIT)
    v = version("T", "Новый", "DEMO-1", doc.report(), "a.docx")
    assert detect([v], doc.fingerprint(), {}, "")[0] == v
    assert detect([v], {}, {}, "")[0] is None
    assert detect([v, dict(v, id="x")], doc.fingerprint(), {}, "")[0] is None
    assert detect([v], {}, {}, "", v["id"])[0] == v


def test_rule_decision():
    """Выбор возможен только в пределах предложенных источниками величин."""
    items = rules("ЗНТ", {})
    idx = next(i for i, r in enumerate(items) if r["key"] == "start")
    with pytest.raises(Problem):
        resolve(items, idx, 5)
    resolve(items, idx, 1)
    assert items[idx]["expected"] == [851, 425]


@pytest.mark.parametrize(
    "old,new",
    [
        ("не", ""),
        ("123", "125"),
        ("Иванов", "Иванову"),
        ("срок", "сроки"),
        ("обязуемся", "можем"),
        ("сумму", "сумма"),
        ("USD", "руб."),
    ],
)
def test_sense(old, new):
    """Защищённые сведения не изменяются даже по рекомендации модели."""
    assert not allowed(old, 0, len(old), new)


def test_ranges():
    """Несовпадение или пересечение запрещает применение всего пакета ИИ."""
    b = [{"id": "a", "text": "ответ", "paragraph": 1}]
    prop = dict(id="a", old="ответ", new="привет", start=0, end=5, kind="Стиль")
    assert not suggestions(b, [prop])[0]["can_apply"]
    for items in ([prop, prop], [dict(prop, end=1)], [dict(prop, old="другое")]):
        with pytest.raises(Problem):
            suggestions(b, items)


def test_outage(monkeypatch):
    """Сбой модели явен и не вызывает демо-корректор."""
    import httpx

    def offline(*args, **kwargs):
        """Имитирует недоступную модель в изолированном тесте."""
        raise httpx.TimeoutException("timeout")

    model = VLM(Settings())
    monkeypatch.setattr(model, "batch", offline)
    items, warnings = model.suggest([dict(text="соответсвии")])
    assert not items and warnings


def test_attachment():
    """Имя без содержания и неоднозначное соответствие не считаются точным."""
    files = [dict(name="Смета 248.pdf", evidence="Смета 249")]
    card = dict(attachments=["Смета 248"])
    assert attachments([], card, files)[0]
    files[0]["evidence"] = "Смета № 1248"
    assert attachments([], card, files)[0]
    files[0]["evidence"] = "Смета № 248"
    assert attachments([], card, files)[1]
    assert attachments([], card, files * 2)[0]


@pytest.mark.parametrize(
    "ext,signed,readonly", [("pdf", False, False), ("docx", True, False), ("docx", False, True)]
)
def test_bad_apply(ext, signed, readonly):
    """Поддельный POST не может применить изменение к заблокированной версии."""
    c = dict(
        files=[
            dict(
                ext=ext,
                signed=signed,
                readonly=readonly,
                issues=[dict(issue_id="i", can_apply=True, edits=[{}])],
            )
        ]
    )
    with pytest.raises(Problem):
        state.choices(c, dict(accepted=["i"], rejected=[], deleted=[]))


def test_retry():
    """Ограничение повторного экспорта теми же решениями и ошибочным файлом."""
    f = dict(file_id="a", version_id="1", signed=False, result_state="failed", issues=[])
    c = dict(files=[f], state="partial", revision=4, card_revision="7", choice_hash=canonical({}))
    body = dict(
        files=state.versions([f]),
        revision=4,
        card_revision="7",
        accepted=[],
        rejected=[],
        deleted=[],
        retry_file_ids=["b"],
    )
    with pytest.raises(Problem):
        state.apply_plan(deepcopy(c), body, "T")
    body["retry_file_ids"] = ["a"]
    state.apply_plan(c, body, "T")
    assert c["state"] == "applying" and c["revision"] == 5
    assert not active(c, dict(kind="preview", revision=4))


def test_external_field():
    """Запрещает загрузку внешнего поля, разбитого между узлами Word."""
    data = BytesIO()
    with ZipFile(BytesIO(letter())) as src, ZipFile(data, "w") as out:
        for path in src.namelist():
            contents = src.read(path)
            if path == "word/document.xml":
                contents = contents.replace(
                    b"<w:body>",
                    b"<w:body><w:p><w:r><w:instrText> INCLU</w:instrText>"
                    b"<w:instrText>DETEXT </w:instrText></w:r></w:p>",
                )
            out.writestr(path, contents)
    with pytest.raises(Problem, match="Внешнее поле"):
        Word(data.getvalue(), LIMIT)


@pytest.mark.parametrize(
    "ext,fmt,count", [("jpeg", "JPEG", 1), ("jpg", "JPEG", 1), ("png", "PNG", 1), ("tiff", "TIFF", 2)]
)
def test_image_frames(ext, fmt, count):
    """Обычный JPEG без атрибута n_frames и все страницы TIFF доходят до предпросмотра."""
    data = BytesIO()
    image = Image.new("RGB", (240, 160), "white")
    options = dict(save_all=True, append_images=[image]) if count > 1 else {}
    image.save(data, format=fmt, **options)
    raw = data.getvalue()
    assert Inspector(Settings()).inspect(raw, ext)["pages"] == count
    with pdf.open(stream=image_pdf(raw, count), filetype="pdf") as out:
        assert out.page_count == count
    if count > 1:
        with pytest.raises(Problem):
            image_pdf(raw, 1)


def test_corrupt():
    """Повреждённые контейнеры, выход из каталога и превышение размера отклоняются."""
    f = BytesIO()
    with ZipFile(f, "w") as archive:
        archive.writestr("../escaped", b"x")
    for raw in (b"PK", f.getvalue()):
        with pytest.raises(Problem):
            Word(raw, LIMIT)
    with pytest.raises(Problem):
        Word(letter(), 100)


def test_store(tmp_path):
    """Идемпотентность, контроль хеша и запрет замены файлов."""
    fs = Storage(tmp_path)
    for name in ["checks/../..", "../etc", ".env"]:
        with pytest.raises(Problem):
            fs.path(name)
    fs.put("checks/o", b"a")
    fs.put("checks/o", b"a")
    with pytest.raises(Problem):
        fs.put("checks/o", b"b")
    with pytest.raises(Problem):
        fs.read("checks/o", digest(b"c"))


def test_timing(caplog):
    """Статус и длительность фиксируются один раз, включая отмену."""
    caplog.set_level(logging.INFO, "letters")

    @timed
    def operation(fail=False):
        """Контрольная синхронная операция."""
        if fail:
            raise ValueError
        return 2

    @timed
    async def asynchronous(error=None):
        """Контрольная асинхронная операция."""
        if error:
            raise error
        return 3

    assert operation() == 2 and operation.__name__ == "operation"
    with pytest.raises(ValueError):
        operation(True)
    assert asyncio.run(asynchronous()) == 3
    for err in (ValueError, asyncio.CancelledError):
        with pytest.raises(err):
            asyncio.run(asynchronous(err))
    assert (
        caplog.text.count("status=success") == 2
        and caplog.text.count("status=error") == 3
        and caplog.text.count("duration_ms=") == 5
    )
