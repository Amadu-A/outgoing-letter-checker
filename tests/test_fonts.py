# tests/test_fonts.py
"""Проверка выбора начертаний и печати кириллицы без реальной корреспонденции."""

from io import BytesIO
from pathlib import Path

import pytest
from docx import Document

from app.config import Settings
from app.infra import printing
from app.infra.word import Word


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (b"Arial|Bold|Arial-BoldMT", "Arial-BoldMT"),
        (b"Arial|Regular|ArialMT", None),
        (b"Arial Narrow|Bold|ArialNarrow-Bold", None),
        (b"Liberation Sans|Bold|LiberationSans-Bold", None),
        (b"Arial|Bold|", None),
    ],
)
def test_font_selection(monkeypatch, response, expected):
    """Одного похожего названия или наклона средствами программы недостаточно."""
    monkeypatch.setattr(printing.subprocess, "check_output", lambda *a, **kw: response)
    assert printing.font_face.__wrapped__("Arial", "Bold") == expected


def test_expected_glyphs(monkeypatch):
    """Другой шрифт одного знака и подмена жирного обычным требуют сверки."""
    monkeypatch.setattr(printing, "font_face", lambda *args: "Arial-BoldMT")
    blocks = [dict(text="А ₽", spans=[dict(start=0, end=3, fmt=dict(font="Arial", b=True))])]
    assert not printing.font_warnings(blocks, {"Arial-BoldMT": set("А₽")})
    for printed in [{"ArialMT": set("А₽")}, {"Arial-BoldMT": {"А"}, "DejaVuSans": {"₽"}}]:
        assert "Arial Bold" in printing.font_warnings(blocks, printed)[0]


def test_wine_is_compatible(monkeypatch):
    """Совместимая гарнитура остаётся явно отмеченной в покрытии."""
    monkeypatch.setattr(printing, "font_face", lambda *args: "WineTahoma")
    blocks = [dict(text="Я", spans=[dict(start=0, end=1, fmt=dict(font="Tahoma"))])]
    assert "Wine" in printing.font_warnings(blocks, {"WineTahoma": {"Я"}})[0]


@pytest.mark.skipif(not Path("/usr/bin/soffice").exists(), reason="Нужен контейнер LibreOffice")
def test_cyrillic_print():
    """Печатает десять начертаний. Без локальных шрифтов проверяет предупреждения."""
    original = Document()
    sample = "Съешь ещё этих мягких французских булок № 123"
    for family, styles in (
        ("Arial", ("Regular", "Bold", "Italic", "Bold Italic")),
        ("Tahoma", ("Regular", "Bold")),
        ("Calibri", ("Regular", "Bold", "Italic", "Bold Italic")),
    ):
        for style in styles:
            run = original.add_paragraph().add_run(sample)
            run.font.name = family
            run.bold = "Bold" in style
            run.italic = "Italic" in style
    out = BytesIO()
    original.save(out)
    data = out.getvalue()
    view = printing.Printout(data, "docx", Settings(), 2)
    assert view.content == printing.normalized(sample) * 10
    notes = view.limits(Word(data, 10 * 1024**2).blocks)
    for label, face in printing.font_faces().items():
        if label.startswith("Tahoma") and "Italic" in label:
            continue
        if not face:
            assert any(label in note for note in notes)
            continue
        assert face in view.fonts
        assert set(printing.normalized(sample)) <= view.glyphs[face]
        assert not any(label in note for note in notes)
        if face.startswith("WineTahoma"):
            assert any("Wine" in note for note in notes)
        if face.startswith("Carlito"):
            assert any("Carlito" in note for note in notes)
