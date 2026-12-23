# app/infra/demo.py
"""Генератор обезличенных контрольных примеров. Реальные исходники не используются."""

from io import BytesIO
from pathlib import Path

import pymupdf as pdf
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH as Align
from docx.shared import Cm, Pt
from PIL import Image

from app.application.catalog import Catalog
from app.domain.core import digest


def letter(number: int = 1, errors: bool = True, repeat: bool = False, pages: int = 1) -> bytes:
    """Создаёт DOCX с раздельными текстовыми узлами и контролируемыми дефектами."""
    doc = Document()
    font = "Tahoma" if number == 1 else "Arial"
    size = 10 if number == 1 else 12
    style = doc.styles["Normal"]
    style.font.name = font
    style.font.size = Pt(size)
    style.paragraph_format.line_spacing = 1
    section = doc.sections[0]
    section.page_width = Cm(21)
    section.page_height = Cm(29.7)
    sender = "Учебный маяк" if number == 1 else "Учебная орбита"
    header = section.header.paragraphs[0]
    header.text = "Отправитель: " + sender
    header.runs[0].bold = True
    header.runs[0].font.size = Pt(17)
    doc.add_paragraph("Исх. № 101 от 01.02.2026")
    address = doc.add_paragraph("Директору ООО «Учебный вектор»")
    address.alignment = Align.RIGHT
    addr = doc.add_paragraph("Образцову И. П." if errors else "Образцову И. С.")
    addr.alignment = Align.RIGHT
    hello = doc.add_paragraph("Уважаемый Иван Сергеевич!")
    hello.alignment = Align.CENTER if number == 1 else Align.LEFT
    hello.runs[0].bold = True
    for page in range(pages):
        if page:
            doc.add_page_break()
        for _ in range(2 if repeat else 1):
            p = doc.add_paragraph()
            p.add_run("В соответ")
            p.add_run("свии" if errors else "ствии")
            p.add_run(" с договором № 48 просим подтвердить сумму 50 000 руб.")
            q = doc.add_paragraph()
            r = q.add_run("Направляем спецификацию")
            if errors:
                r.font.name = "Arial"
                r.font.size = Pt(12)
            q.add_run(" для согласования.")
            for b in (p, q):
                b.alignment = Align.JUSTIFY
                b.paragraph_format.left_indent = Cm(1.25 if number == 1 else 0.25)
                b.paragraph_format.first_line_indent = Cm(0.75 if number == 1 else 1)
            if errors:
                q.paragraph_format.first_line_indent = Cm(0)
    if errors:
        doc.add_paragraph("Приложение: Спецификация на 2 л.")
    doc.add_paragraph("Директор                                          А. В. Образцов")
    executor = doc.add_paragraph("Исполнитель: Учебнов Антон Петрович, +7 (000) 000-00-00")
    executor.runs[0].font.size = Pt(size - 2)
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


def samples() -> dict[str, bytes]:
    """Возвращает набор восьми файлов, включая текстовый PDF и пустой скан."""
    with pdf.open() as doc:
        page = doc.new_page()
        page.insert_text((60, 80), "Specification 48")
        raw = doc.tobytes()
    scan = BytesIO()
    Image.new("RGB", (800, 900), "white").save(scan, format="PNG")
    return {
        "Письмо.docx": letter(),
        "Чистое.docx": letter(errors=False),
        "Повтор.docx": letter(repeat=True),
        "Страницы.docx": letter(pages=3),
        "Орбита.docx": letter(2, False),
        "Спецификация.pdf": raw,
        "Скан.png": scan.getvalue(),
        "Копия.docx": letter(),
    }


def generate(catalog: Catalog) -> dict:
    """Не перезаписывает существующие примеры, повторно использует учебные оригиналы."""
    dest = Path("data/inbox/demo")
    dest.mkdir(parents=True, exist_ok=True)
    total = 0
    for name, data in samples().items():
        p = dest / name
        if not p.exists():
            p.write_bytes(data)
    for i, name in enumerate(("Учебный маяк", "Учебная орбита"), 1):
        p = dest / f"DEMO-{i}.docx"
        if not p.exists():
            p.write_bytes(letter(i, False))
        raw = p.read_bytes()
        total += int(
            catalog.add(
                raw, f"inbox/demo/{p.name}", code=p.stem, name=name, profile=p.stem, training=True
            )[1]
        )
    return dict(new=total, files=8, sha256=digest((dest / "Письмо.docx").read_bytes()))
