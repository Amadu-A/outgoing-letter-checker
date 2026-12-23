# app/cli.py
"""Команды миграции, импорта, диагностики и создания учебных материалов."""

import json
import sys
from pathlib import Path

from app.application.catalog import Catalog
from app.config import Settings
from app.infra.database import Database
from app.infra.importer import inventory, manifests
from app.infra.storage import Storage
from app.infra.validate import Inspector


def main(command: str) -> None:
    """Выводит только счётчики и технические признаки без реальных реквизитов."""
    Path(".tmp/temp").mkdir(parents=True, exist_ok=True)
    if command == "fonts":
        from app.infra.printing import font_faces

        print(json.dumps(font_faces(), indent=2))
        return
    cfg = Settings()
    db = Database(cfg)
    catalog = Catalog(db, Storage(Path("data")), Inspector(cfg))
    if command not in ("inventory", "dry-run"):
        cfg.validate_secrets()
    if command == "migrate":
        db.migrate()
        print("Миграции проверены")
    elif command in ("import", "inventory", "dry-run"):
        root = Path("/sources") if Path("/sources").exists() else Path("data")
        print(json.dumps(inventory(catalog, root, command == "import")))
    elif command == "inbox":
        print("Добавлено черновиков", manifests(catalog, Path("data/inbox")))
    elif command == "alive":
        with db.transaction() as repo:
            sys.exit(0 if repo.alive() else 1)
    elif command == "report":
        with db.transaction() as repo:
            print(
                repo.db.execute("""SELECT count(*) AS versions,count(DISTINCT template) AS profiles,
            count(*)-count(DISTINCT(template,sha)) AS duplicates,count(*) FILTER (WHERE payload->>'ref' IS NULL) AS unlinked,
            count(*) FILTER (WHERE payload->>'training'='true') AS training FROM versions""").fetchone()
            )
    elif command == "demo":
        from app.infra.demo import generate

        print(generate(catalog))
    elif command == "probe":
        from app.infra.shared import probe

        probe(cfg)
    else:
        raise SystemExit("Неизвестная команда")


if __name__ == "__main__":
    main(sys.argv[1])
