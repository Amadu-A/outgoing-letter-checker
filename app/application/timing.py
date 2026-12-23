# app/application/timing.py
"""Время выполнения без параметров вызова, персональных данных и ответов модели."""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import wraps
from inspect import iscoroutinefunction
from time import perf_counter


@contextmanager
def duration(name: str) -> Iterator[None]:
    """Пишет одно событие, включая прерывание асинхронной операции."""
    start = perf_counter()
    status = "error"
    try:
        yield
        status = "success"
    finally:
        logging.getLogger("letters").info(
            "event=operation_timing operation=%s duration_ms=%.2f status=%s",
            name,
            (perf_counter() - start) * 1000,
            status,
        )


def timed(fn: Callable) -> Callable:
    """Измеряет операцию по стабильному имени, не перехватывая исключения."""

    @wraps(fn)
    def sync(*args, **kwargs):
        """Измеряет синхронный сценарий."""
        with duration(fn.__qualname__):
            return fn(*args, **kwargs)

    @wraps(fn)
    async def asynchronous(*args, **kwargs):
        """Включает время ожидания и корректно пропускает отмену."""
        with duration(fn.__qualname__):
            return await fn(*args, **kwargs)

    return asynchronous if iscoroutinefunction(fn) else sync
