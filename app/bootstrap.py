# app/bootstrap.py
"""Точка сборки зависимостей браузера, API и рабочего процесса."""

import logging
from pathlib import Path

from app.application.catalog import Catalog
from app.application.jobs import Tasks
from app.application.service import Service
from app.config import Settings
from app.domain.text import Demo
from app.infra.database import Database
from app.infra.documents import Engine
from app.infra.shared import VLM
from app.infra.storage import Storage


class Container:
    """Собирает один граф для выбранного режима без скрытого перехода в демо."""

    def __init__(self, cfg: Settings | None = None, root: Path = Path("data")):
        """При невалидных секретах прерывает запуск до первого запроса."""
        Path(".tmp/temp").mkdir(parents=True, exist_ok=True)
        logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
        logging.getLogger("letters").setLevel(logging.INFO)
        logging.getLogger("pika").setLevel(logging.CRITICAL)
        self.cfg = c = cfg or Settings()
        c.validate_secrets()
        self.db = Database(c)
        self.files = Storage(root)
        self.engine = Engine(c, self.files, Demo() if c.mode == "local" else VLM(c))
        self.service = Service(self.db, self.files, self.engine, c.file_ttl_hours, c.max_pages)
        self.tasks = Tasks(self.db, self.files, self.engine, c.file_ttl_hours, c.max_pages, c.job_lease)
        self.catalog = Catalog(self.db, self.files, self.engine)
