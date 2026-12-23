# app/application/catalog.py
"""Импорт с дедупликацией, отдельной активацией и журналом решений."""

from app.application.ports import Documents, Files, Store
from app.application.timing import timed
from app.domain.core import require
from app.domain.profiles import detect, identify, resolve, version


def find_version(versions: list[dict], vid: str) -> dict:
    """Ищет конкретную редакцию, без подстановки текущей."""
    v = next((v for v in versions if v["id"] == vid), None)
    require(v, "Редакция не найдена", 404)
    return v


class Catalog:
    """Отделяет первичную поставку, обновление и подтверждение спорного правила."""

    def __init__(self, db: Store, files: Files, documents: Documents):
        """Получает хранилища и валидатор DOCX."""
        self.db = db
        self.files = files
        self.documents = documents

    @timed
    def add(
        self,
        data: bytes,
        source: str,
        links: dict | None = None,
        code: str = "",
        name: str = "",
        profile: str = "",
        ref: str = "",
        external: str = "",
        training: bool = False,
    ) -> tuple[str, bool]:
        """Дубликат не меняет ни активную версию, ни правила, ни файл."""
        report = self.documents.inspect(data, "docx")
        require(
            not report["signed"] and not report["protected"] and not report["directory"],
            "Нужен незаблокированный бланк DOCX",
        )
        initial = links is not None
        if initial:
            code, name, profile, ref = identify(report["features"], source.split("/")[-1][:-5], links)
        with self.db.transaction() as repo:
            if not initial and not training:
                versions = repo.versions()
                match = (
                    next((v for v in reversed(versions) if v["code"] == code and v["active"]), None)
                    if code
                    else detect(versions, report["features"], {}, "")[0]
                )
                if match:
                    code, name = match["code"], match["name"]
                    profile = profile or match["profile"]
                    ref = ref or match["ref"]
                name = name or code
            v = version(
                code,
                name,
                profile,
                report,
                source,
                ref or None,
                external or None,
                draft=not (initial or training),
            )
            v["bytes"] = len(data)
            existing = repo.prepare(v)
            if existing:
                return existing, False
            v["active"] = (
                not v["draft"]
                and not profile.startswith("ЛФ")
                and (profile != "ИП" or any(k.startswith("Ответ") for k in v["features"]["fields"]))
            )
            v["key"] = f"templates/{v['template_id']}/{v['id']}/source.docx"
            self.files.put(v["key"], data)
            repo.insert_version(v, report)
            return v["id"], True

    @timed
    def change(self, vid: str, rev: int, idx: int | None = None, choice: int | None = None) -> None:
        """Проверяет ожидаемую ревизию после блокировки и журналирует выбор."""
        with self.db.transaction() as repo:
            v = find_version(repo.versions(), vid)
            repo.lock("org/" + v["code"])
            v = find_version(repo.versions(), vid)
            require(rev == v["revision"], "Бланк уже изменён. Обновите страницу", 409)
            require(v["rules"], "Сначала требуется профиль с подтверждёнными правилами")
            if idx is not None:
                require(type(choice) is int, "Выберите значение")
                resolve(v["rules"], idx, choice)
                repo.change_rules(
                    v,
                    "Решение по правилу",
                    {"index": idx, "choice": choice, "actor": "Веб"},
                    v["draft"],
                )
            else:
                self.documents.inspect(self.files.read(v["key"], v["sha256"]), "docx")
                if v["draft"]:
                    repo.change_rules(v, "Проверка правил", {"actor": "Веб"}, False)
                repo.change_rules(v, "Активация", {"actor": "Веб"}, False)
