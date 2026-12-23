# app/infra/printing.py
"""Печатный вид и привязка слов к листам. Координаты нормализованы после поворота."""

import re
import subprocess
from collections import defaultdict
from functools import lru_cache
from io import BytesIO

import pymupdf as pdf
from PIL import Image, ImageOps

from app.config import Settings
from app.domain.core import require
from app.infra.office import convert


def normalized(text: str) -> str:
    """Игнорирует пробелы и мягкие переносы, сохраняя значимые символы."""
    return re.sub(r"[\s\u00ad]", "", text)


def rectangle(box: pdf.Rect, page: pdf.Page) -> list[float]:
    """Переводит координаты неповёрнутого текста в доли отображаемой страницы."""
    r = (box * page.rotation_matrix) & page.rect
    w, h = page.rect.width, page.rect.height
    return [max(0, min(1, v)) for v in (r.x0 / w, r.y0 / h, r.width / w, r.height / h)]


def image_pdf(data: bytes, max_pages: int) -> bytes:
    """Сохраняет отдельные листы TIFF, учитывает ориентацию камеры."""
    with Image.open(BytesIO(data)) as img, pdf.open() as result:
        frames = getattr(img, "n_frames", 1)
        require(frames <= max_pages, "Слишком много страниц", 413)
        for i in range(frames):
            img.seek(i)
            picture = ImageOps.exif_transpose(img).convert("RGB")
            out = BytesIO()
            picture.save(out, format="PNG")
            page = result.new_page(width=picture.width, height=picture.height)
            page.insert_image(page.rect, stream=out.getvalue())
        return result.tobytes()


def ocr(pix: pdf.Pixmap, timeout: int) -> list[tuple]:
    """Распознаёт только страницу без пригодного текста. TSV даёт координаты слов."""
    proc = subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "rus+eng", "tsv"],
        input=pix.tobytes("png"),
        capture_output=True,
        timeout=timeout,
        check=True,
    )
    out = []
    for row in proc.stdout.decode().splitlines()[1:]:
        cols = row.split("\t")
        if len(cols) < 12 or not cols[11].strip() or float(cols[10]) < 35:
            continue
        x, y, w, h = map(int, cols[6:10])
        out.append(
            (cols[11], [x / pix.width, y / pix.height, w / pix.width, h / pix.height], tuple(cols[1:5]))
        )
    return out


@lru_cache(maxsize=16)
def has_font(name: str, style: str = "Regular") -> bool:
    """Сверяет фактически выбранное семейство и начертание fontconfig."""
    try:
        result = subprocess.check_output(
            ["fc-match", "-f", "%{family}|%{style}", name + ":style=" + style], timeout=4
        ).decode()
        family, variant = result.split("|")
        return name in family.split(",") and style in variant.split(",")
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def font_report() -> dict:
    """Отмечает подмены требуемых начертаний независимо от значений XML."""
    return {
        f"{name} {style}": has_font(name, style)
        for name in ("Arial", "Tahoma")
        for style in ("Regular", "Bold", "Italic", "Bold Italic")
    }


class Printout:
    """Постраничный индекс с точными координатами символов и подписью источника текста."""

    def __init__(self, data: bytes, ext: str, cfg: Settings, remaining: int):
        """PDF читается напрямую, редактируемый оригинал всегда печатается с новой копии."""
        require(remaining > 0, "Превышено число страниц", 413)
        self.warnings = []
        self.pages = []
        self.blocks = []
        self.chars = []
        self.lines = []
        self.fonts = set()
        self.source = (
            data
            if ext == "pdf"
            else convert(data, ext, cfg.convert_timeout)
            if ext in ("doc", "docx")
            else image_pdf(data, remaining)
        )
        self.geometry = []
        with pdf.open(stream=self.source, filetype="pdf") as doc:
            require(0 < len(doc) <= remaining, "Превышено число страниц комплекта", 413)
            for i, page in enumerate(doc, 1):
                require(page.rect.width > 0 and page.rect.height > 0, "Пустая область PDF")
                factor = min(
                    2.5,
                    1600 / page.rect.width,
                    2400 / page.rect.height,
                    (cfg.max_pixels / page.rect.get_area()) ** 0.5,
                )
                pix = page.get_pixmap(matrix=pdf.Matrix(factor, factor), annots=False)
                self.pages.append((pix.width, pix.height, pix.tobytes("png")))
                words = []
                for idx, block in enumerate(
                    page.get_text("rawdict", flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES)[
                        "blocks"
                    ]
                ):
                    for j, line in enumerate(block.get("lines", [])):
                        for span in line["spans"]:
                            self.fonts.add(span["font"].split("+")[-1])
                            for c in span["chars"]:
                                words.append((c["c"], rectangle(pdf.Rect(c["bbox"]), page), (idx, j)))
                scan = not re.search(r"[а-яА-Яa-z0-9]{2}", "".join(w[0] for w in words))
                if scan and ext != "docx":
                    try:
                        pix = (
                            page.get_pixmap(
                                matrix=pdf.Matrix(factor * 1.35, factor * 1.35), annots=False
                            )
                            if pix.width * pix.height * 2 < cfg.max_pixels
                            else pix
                        )
                        words = ocr(pix, cfg.ocr_timeout)
                    except (OSError, subprocess.SubprocessError):
                        words = []
                        self.warnings.append(f"Стр. {i}. Ошибка или таймаут OCR")
                if not any(w[0].strip() for w in words):
                    self.warnings.append(f"Стр. {i}. Текст не распознан")
                self._index(i, words, scan)
                self._geometry(page, i)
        self.content = "".join(self.chars)

    def _index(self, page: int, words: list[tuple], scan: bool) -> None:
        """Фиксирует соответствие символов, строк и координат в порядке печати."""
        grouped = defaultdict(list)
        for word, rect, line in words:
            if rect[2] and rect[3]:
                grouped[line].append((word, rect))
        for line, items in grouped.items():
            text = (" " if scan else "").join(w for w, _ in items)
            n = len(self.blocks) + 1
            if not text.strip():
                continue
            self.blocks.append(
                dict(
                    id=f"page{page}:{n}",
                    paragraph=n,
                    page=page,
                    text=text,
                    ocr=scan,
                    offset=len(self.chars),
                    description=f"Страница {page}, строка {n}",
                )
            )
            for word, box in items:
                for char in normalized(word):
                    self.chars.append(char)
                    self.lines.append((page, line, box))

    def _geometry(self, page: pdf.Page, n: int) -> None:
        """Сохраняет зоны графики и лист в мм для проверки полей и пересечений."""
        graphics = [rectangle(pdf.Rect(d["bbox"]), page) for d in page.get_image_info()]
        self.geometry.append(
            dict(
                page=n,
                width=page.rect.width * 25.4 / 72,
                height=page.rect.height * 25.4 / 72,
                images=graphics,
            )
        )

    def positions(self, blocks: list[dict]) -> dict:
        """Совпадение целого абзаца и номера в группе исключает выбор первого повтора."""
        groups = defaultdict(list)
        result = {}
        for b in blocks:
            if "offset" in b:
                result[b["id"]] = b["offset"]
            elif normalized(b["text"]):
                groups[normalized(b["text"])].append(b["id"])
        for text, ids in groups.items():
            if len(text) < 2:
                continue
            matches = [m.start() for m in re.finditer(re.escape(text), self.content)]
            if len(matches) == len(ids):
                for key, start in zip(ids, matches, strict=True):
                    result[key] = start
        return result

    def locate(self, blocks: list[dict], issues: list[dict], after: bool = False) -> dict:
        """Учитывает сдвиг следующих диапазонов и повторную разбивку на страницы."""
        starts = self.positions(blocks)
        texts = {b["id"]: b["text"] for b in blocks}
        locations = {}
        shifts = defaultdict(list)
        if after:
            for item in issues:
                if item["selected"]:
                    for e in item["edits"]:
                        if e["key"] in ("text", "header"):
                            shifts[e["block"]].append(e)
        for item in issues:
            loc = item["location"]
            key = loc.get("block_id")
            if key not in starts:
                continue
            x, y = loc["start"], loc["end"]
            a = x + sum(len(e["value"]) - e["end"] + e["start"] for e in shifts[key] if e["end"] <= x)
            z = y + sum(len(e["value"]) - e["end"] + e["start"] for e in shifts[key] if e["end"] <= y)
            if item["kind"] == "formatting":
                a, z = 0, len(texts[key])
            left = starts[key] + len(normalized(texts[key][:a]))
            right = starts[key] + len(normalized(texts[key][:z]))
            areas = defaultdict(list)
            for page, line, box in self.lines[left:right]:
                areas[(page, line)].append(box)
            if not areas:
                continue
            page = next(iter(areas))[0]
            boxes = []
            for (p, _), seq in areas.items():
                if p != page:
                    continue
                xx = min(t[0] for t in seq)
                yy = min(t[1] for t in seq)
                boxes.append(
                    [
                        xx,
                        yy,
                        min(1 - xx, max(t[0] + t[2] for t in seq) - xx),
                        min(1 - yy, max(t[1] + t[3] for t in seq) - yy),
                    ]
                )
            locations[item["issue_id"]] = dict(page=page, rectangles=boxes)
        return locations

    def limits(self, blocks: list[dict]) -> list[str]:
        """Проверяет реальную гарнитуру печати и сквозную нумерацию."""
        notes = self.warnings.copy()
        for font in ("Tahoma", "Arial"):
            required = {
                " ".join(
                    style for flag, style in (("b", "Bold"), ("i", "Italic")) if s["fmt"].get(flag)
                )
                or "Regular"
                for b in blocks
                for s in b.get("spans", [])
                if s["fmt"].get("font") == font
            }
            if required and (
                not all(has_font(font, style) for style in required)
                or not any(font.lower() in f.lower() for f in self.fonts)
            ):
                notes.append(f"Подмена шрифта {font}. Геометрия требует сверки")
        if len(self.pages) > 1:
            for page in range(1, len(self.pages) + 1):
                footer = "".join(
                    c
                    for c, (p, _, r) in zip(self.chars, self.lines, strict=True)
                    if p == page and r[0] > 0.65 and r[1] > 0.89
                )
                if (page == 1 and re.search(r"(?:лист)?1$", footer, re.I)) or (
                    page > 1 and footer != str(page)
                ):
                    notes.append(f"Стр. {page}. Проверьте номер справа внизу")
        return notes
