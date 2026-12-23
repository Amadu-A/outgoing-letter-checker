# app/application/service.py
"""Единая граница транзакций двух транспортов, версий, решений и доступности."""

from pathlib import Path

from app.application.catalog import find_version
from app.application.ports import Documents, Files, Store
from app.application.timing import timed
from app.domain import state
from app.domain.core import canonical, digest, require


class Service:
    """Управляет жизненным циклом комплекта, сохраняя исходные байты и историю."""

    def __init__(self, db: Store, files: Files, documents: Documents, ttl: int, max_pages: int):
        """Принимает адаптеры и согласованные ограничения."""
        self.db = db
        self.files = files
        self.documents = documents
        self.ttl = ttl
        self.max_pages = max_pages

    @timed
    def create(self, meta: dict, raw: list[bytes], key: str, client: str, explicit: str = "") -> dict:
        """Регистрирует полный комплект, ставит одно задание только после успешной записи."""
        require(
            len(raw) == len(meta["files"]) == len({f["file_id"] for f in meta["files"]}),
            "Неверное количество или повторный ID файла",
        )
        fp = canonical([meta, [digest(b) for b in raw], explicit])
        args = (client, "create", key, fp)
        with self.db.transaction() as repo:
            old = repo.receipt(*args)
            if old:
                return old
            if explicit:
                require(
                    not find_version(repo.versions(), explicit)["draft"], "Бланк ещё не активирован"
                )
            c = state.initial(meta, client, args)
            total = 0
            for index, (item, data) in enumerate(zip(meta["files"], raw, strict=True)):
                ext = Path(item["name"]).suffix.lower().lstrip(".")
                facts = self.documents.inspect(data, ext)
                require(not facts.get("directory"), "Справочник ссылок не является письмом")
                total += facts["pages"]
                require(total <= self.max_pages, "Превышено число страниц", 413)
                root = f"checks/{c['check_id']}/{item['file_id']}"
                original = root + "/original/source." + ext
                f = dict(
                    item,
                    input=item,
                    main=index == 0,
                    root=root,
                    original=original,
                    sha256=digest(data),
                    ext=ext,
                    explicit=explicit if not index else "",
                    signature_detected=facts["signed"],
                    coverage="pending",
                    issues=[],
                    result_state="none",
                )
                c["files"].append(f)
            for f, data in zip(c["files"], raw, strict=True):
                self.files.put(f["original"], data)
            repo.save(c, "Создание", {"actor": c["initiator"]})
            repo.enqueue(c, "review")
            return repo.receipt(*args, state.receipt(c))

    def get(self, cid: str) -> dict:
        """Опрос не меняет ни прогресс, ни ревизию."""
        with self.db.transaction() as repo:
            return repo.get(cid)

    def history(self, **params) -> list[dict]:
        """История всех клиентов, без повторного анализа."""
        with self.db.transaction() as repo:
            return repo.history(**params)

    def summary(self, cid: str) -> dict:
        """Возвращает события и итерации отдельно от рабочего списка."""
        with self.db.transaction() as repo:
            c = repo.get(cid)
            return dict(log=repo.log(cid), iterations=repo.history(doc=c["document_id"]))

    def cancel(self, cid: str) -> dict:
        """Поздняя доставка не может вернуть отменённую попытку в работу."""
        with self.db.transaction() as repo:
            c = repo.get(cid, True)
            if c["state"] != "cancelled":
                require(c["state"] in ("queued", "running"), "Отмена недоступна", 409)
                c.update(state="cancelled", reason="Проверка отменена", revision=c["revision"] + 1)
                state.expiry(c, self.ttl)
                repo.save(c, "Отмена", {"actor": "Веб"})
            return {"state": "cancelled"}

    @timed
    def switch(self, cid: str, fid: str, vid: str, rev: int) -> dict:
        """Сохраняет прежнюю итерацию, пересчитывает новый комплект от оригиналов."""
        with self.db.transaction() as repo:
            c = repo.get(cid, True)
            state.editable_check(c, rev)
            state.file_by_id(c, fid)
            if vid:
                require(not find_version(repo.versions(), vid)["draft"], "Редакция не подтверждена")
            new = state.initial(c, "web", ("switch", cid, rev, fid, vid))
            new["iteration"] += 1
            for f in c["files"]:
                item = f["input"]
                root = f"checks/{new['check_id']}/{f['file_id']}"
                path = root + "/original/source." + f["ext"]
                self.files.put(path, self.files.read(f["original"], f["sha256"]))
                new["files"].append(
                    dict(
                        item,
                        input=item,
                        root=root,
                        main=f["main"],
                        original=path,
                        ext=f["ext"],
                        sha256=f["sha256"],
                        signature_detected=f["signature_detected"],
                        explicit=vid if f["file_id"] == fid else f.get("explicit", ""),
                        coverage="pending",
                        issues=[],
                        result_state="none",
                    )
                )
            c.update(successor=new["check_id"], revision=rev + 1)
            repo.save(c, "Смена бланка", {"actor": "Веб", "version": vid, "file_id": fid})
            repo.save(new, "Новая итерация", {"parent": cid})
            repo.enqueue(new, "review")
            return state.receipt(new)

    @timed
    def decisions(self, cid: str, body: dict) -> dict:
        """Протоколирует действие и инициирует только необходимый пересчёт."""
        with self.db.transaction() as repo:
            c = repo.get(cid, True)
            state.editable_check(c, body["revision"])
            changes = state.choices(c, body, True)
            require(changes, "Не выбрано замечание")
            state.decide(c, changes, "Веб")
            c.update(revision=c["revision"] + 1, preview_pending=True, preview_error="")
            repo.save(c, "Решения", dict(actor="Веб", changes=changes))
            repo.enqueue(c, "preview")
            return {"revision": c["revision"]}

    @timed
    def apply(self, cid: str, body: dict, key: str, client: str) -> dict:
        """Идемпотентность проверяется до revision. Актуальность проверяет и worker."""
        args = (client, "apply", key, canonical([cid, body]))
        with self.db.transaction() as repo:
            old = repo.receipt(*args)
            if old:
                return old
            c = repo.get(cid, True)
            actor = body["actor"] if client == "1c" else "Веб"
            changes = state.apply_plan(c, body, actor)
            for f in c["files"]:
                self.files.read(f["original"], f["sha256"])
            repo.save(c, "Подтверждение", dict(actor=actor, changes=changes))
            repo.enqueue(c, "apply")
            return repo.receipt(*args, state.receipt(c))

    def download(self, cid: str, fid: str) -> tuple[str, bytes]:
        """Отдаёт только сверенную копию с действующим сроком."""
        c = self.get(cid)
        f = state.file_by_id(c, fid)
        state.valid_time(c)
        require(
            f["result_state"] == "ready" and c["state"] in ("completed", "partial"),
            "Готового результата нет",
            409,
        )
        return Path(f["name"]).stem + " — исправлено.docx", self.files.read(
            f["result_key"], f["result_sha256"]
        )

    def preview(self, cid: str, fid: str, side: str, rev: int, page: int) -> dict | bytes:
        """Старый запрос не получает карту от новой версии."""
        c = self.get(cid)
        f = state.file_by_id(c, fid)
        state.valid_time(c)
        require(
            c["revision"] == rev and side in ("before", "after") and f.get(side), "Вид недоступен", 409
        )
        require(side == "before" or not c.get("preview_pending"), "Пересчёт предпросмотра", 409)
        snap = f[side]
        if page:
            require(1 <= page <= len(snap["pages"]), "Страница не найдена", 404)
            return self.files.read(snap["pages"][page - 1]["key"])
        return dict(
            revision=rev,
            locations=snap["locations"],
            pages=[dict(width=p["width"], height=p["height"]) for p in snap["pages"]],
        )

    def expire(self) -> None:
        """Сначала блокирует завершённую задачу, удаляет только её рабочие файлы."""
        with self.db.transaction() as repo:
            for c in repo.expired():
                self.files.expire(c["check_id"])
                for f in c["files"]:
                    f.update(result_state="expired")
                    for k in ("before", "after", "cache"):
                        f.pop(k, None)
                c.update(expired=True)
                repo.save(c, "Срок хранения файла истёк")
