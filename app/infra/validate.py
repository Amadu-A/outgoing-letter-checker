# app/infra/validate.py
"""Проверка формата по содержимому. Вложения не исполняются и не извлекаются на диск."""

from io import BytesIO
from pathlib import Path

import olefile
import pymupdf as pdf
from PIL import Image

from app.config import Settings
from app.domain.core import Problem, require
from app.infra.word import Word


class Inspector:
    """Общая проверка перед приёмом в очередь и регистрацией эталона."""

    def __init__(self, cfg: Settings):
        """Берёт ограничения только из согласованных настроек."""
        self.cfg = cfg
        self.limit = cfg.max_unpack_mb * 1024**2

    def inspect(self, data: bytes, ext: str) -> dict:
        """Возвращает достоверные признаки и известное число страниц."""
        require(len(data) <= self.cfg.max_file_mb * 1024**2, "Слишком большой файл", 413)
        try:
            if ext == "docx":
                doc = Word(data, self.limit)
                return dict(doc.report(), directory=doc.directory(), pages=0)
            if ext == "pdf" and data.startswith(b"%PDF-"):
                with pdf.open(stream=data, filetype="pdf") as doc:
                    require(not doc.needs_pass and doc.page_count, "Нужен PDF без пароля", 415)
                    return dict(
                        pages=doc.page_count, signed=doc.get_sigflags() > 0 or b"/ByteRange" in data
                    )
            if ext == "doc" and olefile.isOleFile(BytesIO(data)):
                with olefile.OleFileIO(BytesIO(data)) as doc:
                    require(
                        doc.exists("WordDocument")
                        and not any("vba" in "/".join(x).lower() for x in doc.listdir()),
                        "DOC не поддержан или содержит макросы",
                        415,
                    )
                return dict(pages=0, signed=False)
            formats = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "tif": "TIFF", "tiff": "TIFF"}
            if ext in formats:
                with Image.open(BytesIO(data)) as img:
                    require(img.format == formats[ext], "Формат изображения не совпадает", 415)
                    frames = getattr(img, "n_frames", 1)
                    require(frames <= self.cfg.max_pages, "Превышено число страниц", 413)
                    for i in range(frames):
                        img.seek(i)
                        require(
                            img.width * img.height <= self.cfg.max_pixels,
                            "Превышено число пикселей",
                            413,
                        )
                    return dict(pages=frames, signed=False)
        except Problem:
            raise
        except Exception as exc:
            raise Problem("Не удалось прочитать структуру файла", 415) from exc
        raise Problem("Формат не поддержан или сигнатура не совпадает", 415)


def extension(name: str) -> str:
    """Нормализует расширение для выбора конвертера."""
    return Path(name).suffix.lower().lstrip(".")
