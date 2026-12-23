# app/domain/core.py
"""Безопасные ошибки и общие представления данных комплекта."""

import hashlib
import json
from datetime import UTC, datetime
from uuid import uuid4


class Problem(Exception):
    """Предметный отказ с безопасным сообщением для пользователя."""

    def __init__(self, message: str, status: int = 422):
        """Отделяет сведения для клиента от исключений драйвера."""
        self.status = status
        super().__init__(message)


def require(condition: object, message: str, status: int = 422) -> None:
    """Прерывает операцию до изменения состояния при нарушении условия."""
    if not condition:
        raise Problem(message, status)


def uid() -> str:
    """Независимый идентификатор попытки, файла или события."""
    return uuid4().hex


def now() -> str:
    """Дата события в UTC для журнала и контракта 1С."""
    return datetime.now(UTC).isoformat()


def digest(data: bytes) -> str:
    """Отпечаток неизменяемого файла."""
    return hashlib.sha256(data).hexdigest()


def canonical(data: object) -> str:
    """Отпечаток JSON без учёта форматирования и порядка ключей."""
    return digest(json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":")).encode())
