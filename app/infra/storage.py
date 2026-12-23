# app/infra/storage.py
"""Адресное хранилище. Относительные ключи проверяются перед каждой операцией."""

import os
import shutil
from pathlib import Path

from app.domain.core import digest, require, uid


class Storage:
    """Запись без замены оригинала. Незавершённый объект допускает повтор по хешу."""

    def __init__(self, root: Path):
        """Фиксирует корень и исключает относительные обходы."""
        self.root = root.resolve()

    def path(self, key: str) -> Path:
        """Проверяет границы корня и назначение подкаталога."""
        p = (self.root / key).resolve()
        require(
            p.is_relative_to(self.root)
            and p != self.root
            and p.relative_to(self.root).parts[0] in ("templates", "checks", "inbox"),
            "Неверный ключ файла",
        )
        return p

    def read(self, key: str, sha: str = "") -> bytes:
        """Контролирует целостность оригинала перед преобразованием."""
        path = self.path(key)
        require(path.is_file(), "Файл недоступен", 410)
        data = path.read_bytes()
        require(not sha or digest(data) == sha, "Изменилась версия файла", 409)
        return data

    def put(self, key: str, data: bytes) -> None:
        """Публикует только целиком записанный файл на том же диске."""
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name("." + uid() + ".tmp")
        try:
            with tmp.open("xb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                require(path.read_bytes() == data, "Другая редакция по тому же ключу", 409)
        finally:
            tmp.unlink(missing_ok=True)

    def expire(self, check_id: str) -> None:
        """Удаляет только каталог явно просроченной проверки, журнал находится в БД."""
        key = "checks/" + check_id
        path = self.path(key)
        require(
            len(check_id) == 32
            and check_id.isalnum()
            and path.parent == self.root / "checks"
            and path.name == check_id,
            "Неверный ID",
        )
        if path.is_dir():
            shutil.rmtree(path)
