# app/application/ports.py
"""Контракты внешних ресурсов приложения."""

from contextlib import AbstractContextManager
from typing import Protocol


class Files(Protocol):
    """Относительные ключи приватных объектов."""

    def put(self, key: str, data: bytes) -> None:
        """Сохраняет новый объект."""

    def read(self, key: str, sha: str = "") -> bytes:
        """Возвращает только ожидаемую версию."""

    def expire(self, check_id: str) -> None:
        """Удаляет истёкшие файлы одной проверки."""


class Records(Protocol):
    """Операции с текущим состоянием в одной транзакции."""

    def get(self, cid: str, lock: bool = False) -> dict:
        """Снимок проверки с опциональной блокировкой."""

    def save(self, c: dict, action: str = "", detail: dict | None = None) -> None:
        """Сохраняет проверку и событие."""

    def enqueue(self, c: dict, kind: str) -> None:
        """Ставит задание с привязкой к ревизии."""

    def receipt(
        self, client: str, operation: str, key: str, fingerprint: str, response: dict | None = None
    ) -> dict | None:
        """Проверяет или регистрирует ключ повтора."""

    def versions(self) -> list[dict]:
        """Каталог редакций."""

    def history(
        self, doc: str = "", query: str = "", code: str = "", days: int = 0, page: int = 1
    ) -> list[dict]:
        """Отфильтрованная история."""

    def log(self, cid: str) -> list[dict]:
        """Журнал решений и сохранений."""

    def lock(self, key: str) -> None:
        """Сериализует создание и активацию."""

    def prepare(self, v: dict) -> str | None:
        """Проверяет дубликат версии."""

    def insert_version(self, v: dict, audit: dict) -> None:
        """Фиксирует источник и нормы."""

    def change_rules(self, v: dict, action: str, detail: dict, draft: bool) -> None:
        """Добавляет редакцию или событие выбора."""

    def template_log(self, tid: str) -> list[dict]:
        """Возвращает журнал бланка."""

    def renew(self, job: dict, seconds: int) -> bool:
        """Проверяет владение при фиксации результата."""

    def expired(self) -> list[dict]:
        """Ищет истёкшие комплекты без активных задач."""


class Store(Protocol):
    """Фабрика коротких транзакций."""

    def transaction(self) -> AbstractContextManager[Records]:
        """Объединяет смену состояния и создание работы."""


class Proofreader(Protocol):
    """Корректор не управляет записью документа."""

    def suggest(self, blocks: list[dict]) -> tuple[list[dict], list[str]]:
        """Предложения и ограничения покрытия."""


class Documents(Protocol):
    """Разбор и визуализация документов на обработчике."""

    def inspect(self, data: bytes, ext: str) -> dict:
        """Проверяет сигнатуру и пригодность формата."""

    def analyze(self, c: dict, f: dict, data: bytes, versions: list[dict], remaining: int) -> dict:
        """Возвращает независимый результат файла."""

    def render(self, f: dict, data: bytes, save: bool = False) -> dict:
        """Применяет решения от оригинала и проверяет печатный вид."""
