# app/application/jobs.py
"""Фоновый расчёт. Снимки по файлам позволяют возобновить прерванное задание."""

from app.application.ports import Documents, Files, Store
from app.application.timing import timed
from app.domain.checks import attachments
from app.domain.core import Problem, require
from app.domain.state import expiry


def active(c: dict, job: dict) -> bool:
    """Проверяет и счётчик, и состояние перед каждой записью."""
    return (
        c["revision"] == job["revision"]
        and c["state"]
        in {"review": ("queued", "running"), "apply": ("applying",), "preview": ("reviewed",)}[
            job["kind"]
        ]
    )


class Tasks:
    """Исполнение за пределами транзакции с условной фиксацией результата."""

    def __init__(self, db: Store, files: Files, documents: Documents, ttl: int, pages: int, lease: int):
        """Подключает те же границы приложения, что и при загрузке."""
        self.db = db
        self.files = files
        self.documents = documents
        self.ttl = ttl
        self.pages = pages
        self.lease = lease

    @timed
    def process(self, job: dict) -> None:
        """Перед каждым файлом перечитывает решение. Запоздалый результат отбрасывается."""
        cid = job["check_id"]
        kind = job["kind"]
        with self.db.transaction() as repo:
            c = repo.get(cid, True)
            if not active(c, job):
                return
            if kind == "review":
                c["state"] = "running"
                if "catalog" not in c:
                    c["catalog"] = repo.versions()
                repo.save(c)
        remaining = self.pages
        for index, f in enumerate(c["files"]):
            if kind == "review" and f["coverage"] != "pending":
                remaining -= f.get("pages", 0)
                continue
            if kind == "apply" and f["result_state"] != "pending":
                continue
            if kind == "preview" and not f.get("before"):
                continue
            with self.db.transaction() as repo:
                if not active(repo.get(cid), job):
                    return
            try:
                data = self.files.read(f["original"], f["sha256"])
                if kind == "review":
                    self.documents.analyze(c, f, data, c["catalog"], remaining)
                    remaining -= f.get("pages", 0)
                else:
                    if kind == "apply":
                        require(
                            not f["readonly"] and not f["signed"] and not f["signature_detected"],
                            "Файл доступен только для чтения",
                        )
                        f.update(self.documents.render(f, data, True))
                        for i in f["issues"]:
                            i["applied"] = i["selected"]
                    f.update(self.documents.render(f, data))
            except Exception as exc:
                reason = (
                    str(exc) if isinstance(exc, Problem) else "Не удалось безопасно обработать файл"
                )
                if kind == "review":
                    f.update(coverage="failed", reason=reason, issues=[], readonly=True)
                elif kind == "apply":
                    f.update(result_state="failed", result_error=reason)
                else:
                    raise
            with self.db.transaction() as repo:
                current = repo.get(cid, True)
                if not active(current, job) or not repo.renew(job, self.lease):
                    return
                current["files"][index] = f
                if kind != "preview":
                    current["progress"] = int((index + 1) * 95 / len(c["files"]))
                repo.save(current)
        with self.db.transaction() as repo:
            c = repo.get(cid, True)
            if not active(c, job) or not repo.renew(job, self.lease):
                return
            if kind == "preview":
                c.update(preview_pending=False, preview_error="")
                repo.save(c)
                return
            if kind == "review":
                first = c["files"][0]
                if first["coverage"] != "failed":
                    issues, found = attachments(
                        first.get("attachment_blocks", []), c["card"], c["files"][1:]
                    )
                    first["issues"] += issues
                    first["matched"] = found
                for f in c["files"]:
                    f.pop("evidence", None)
                    f.pop("attachment_blocks", None)
                c.pop("catalog", None)
                c["state"] = "reviewed"
            else:
                c["state"] = (
                    "partial" if any(f["result_state"] == "failed" for f in c["files"]) else "completed"
                )
            c.update(progress=100, revision=c["revision"] + 1)
            expiry(c, self.ttl)
            details = {
                f["file_id"]: [i["issue_id"] for i in f["issues"] if i["applied"]] for f in c["files"]
            }
            repo.save(
                c, "Сохранение" if kind == "apply" else "Проверка", details if kind == "apply" else {}
            )
