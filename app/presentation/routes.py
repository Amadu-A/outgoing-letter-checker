# app/presentation/routes.py
"""Оба HTTP-транспорта вызывают один сценарий. Секрет интеграции не используется в UI."""

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.concurrency import run_in_threadpool

from app.application.catalog import find_version
from app.bootstrap import Container
from app.domain.core import require
from app.domain.profiles import NORMS
from app.presentation.contract import SPEC, key, parse, public, uploads, validate

DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
TEMPLATES = Environment(loader=FileSystemLoader("app/templates"), autoescape=select_autoescape())
WEB = "/ui-api/v1"
EXT = "/api/v1"


def binary(name: str, data: bytes) -> Response:
    """Имя UTF-8 кодируется независимо от содержимого заголовков."""
    return Response(
        data,
        media_type=DOCX,
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(name, safe="")},
    )


def router(container: Container) -> APIRouter:
    """Регистрирует ровно четыре операции 1С, внутренние операции и страницы."""
    r = APIRouter()
    service = container.service
    cfg = container.cfg

    @r.get("/health/live")
    def live() -> dict:
        """Проверка процесса без внешних запросов."""
        return {"status": "ok"}

    @r.get("/health/ready")
    def ready() -> JSONResponse:
        """Оценка готовности БД и пульса worker с учётом зависимостей."""
        try:
            with container.db.transaction() as repo:
                ok = repo.alive()
            reason = "Нет связи с обработчиком или зависимостями"
        except Exception:
            ok = False
            reason = "Нет связи с базой"
        return JSONResponse(
            dict(status="ready" if ok else "not ready", mode=cfg.mode, reason="" if ok else reason),
            200 if ok else 503,
        )

    @r.get("/openapi.json")
    def spec() -> dict:
        """Единственный публичный контракт интеграции."""
        return SPEC

    @r.get("/docs", response_class=HTMLResponse)
    def docs() -> str:
        """Локальный Swagger без сохранения авторизации."""
        return TEMPLATES.get_template("swagger.html").render()

    @r.get("/docs/1C_API.md")
    def guide() -> Response:
        """Инструкция доступна внутри сети рядом со Swagger."""
        return Response(Path("docs/1C_API.md").read_bytes(), media_type="text/plain")

    @r.get("/")
    @r.get("/history")
    @r.get("/templates")
    @r.get("/checks/{cid}")
    def pages(req: Request, cid: str = "") -> Response:
        """Один базовый шаблон для четырёх рабочих страниц."""
        page = {"/": "upload", "/history": "history", "/templates": "templates"}.get(
            req.url.path, "results"
        )
        return HTMLResponse(
            TEMPLATES.get_template(page + ".html").render(
                page=page,
                cid=cid,
                local=cfg.mode == "local",
                max_files=cfg.max_files,
                max_file=cfg.max_file_mb,
                max_batch=cfg.max_batch_mb,
            )
        )

    @r.post(EXT + "/checks", operation_id="createCheck")
    @r.post(WEB + "/checks")
    async def create(req: Request) -> Response:
        """Читает multipart асинхронно, тяжёлую проверку передаёт в рабочий поток."""
        k = key(req)
        client = req.state.client
        meta, raw, vid = await uploads(req, cfg, client == "web")
        result = await run_in_threadpool(service.create, meta, raw, k, client, vid)
        return JSONResponse(result, 202, headers={"Retry-After": "2"})

    @r.get(EXT + "/checks/{check_id}", operation_id="getCheck")
    @r.get(WEB + "/checks/{check_id}")
    @r.get(WEB + "/checks/{check_id}/results")
    def poll(req: Request, check_id: str) -> Response:
        """Статус и согласованная ревизия. Опрос не имеет побочных эффектов."""
        return JSONResponse(
            public(service.get(check_id), req.state.client == "web"), headers={"Retry-After": "2"}
        )

    @r.post(EXT + "/checks/{check_id}/apply", operation_id="applyCheck")
    @r.post(WEB + "/checks/{check_id}/apply")
    async def apply(req: Request, check_id: str) -> Response:
        """Принимает только полный набор решений со снимком версий."""
        body = validate(parse(await req.body()), "Apply")
        result = await run_in_threadpool(service.apply, check_id, body, key(req), req.state.client)
        return JSONResponse(result, 202, headers={"Retry-After": "2"})

    @r.get(EXT + "/checks/{check_id}/files/{file_id}/result", operation_id="downloadResult")
    @r.get(WEB + "/checks/{check_id}/files/{file_id}/result")
    def download(check_id: str, file_id: str) -> Response:
        """Выдаёт только готовый файл текущей проверки."""
        return binary(*service.download(check_id, file_id))

    @r.get(WEB + "/checks")
    def history(query: str = "", code: str = "", days: int = 0, page: int = 1) -> list:
        """Поиск и страницы истории."""
        require(0 <= days <= 36500 and 0 < page < 1000000, "Неверное окно поиска")
        return service.history(query=query, code=code, days=days, page=page)

    @r.get(WEB + "/documents/{doc}/checks")
    def iterations(doc: str) -> list:
        """Проверки одного документа."""
        return service.history(doc=doc)

    @r.get(WEB + "/checks/{cid}/summary")
    def summary(cid: str) -> dict:
        """Включает доступ к журналу удалённых замечаний."""
        return dict(check=public(service.get(cid), True), **service.summary(cid))

    @r.post(WEB + "/checks/{cid}/cancel")
    def cancel(cid: str) -> dict:
        """Повторная отмена безопасна."""
        return service.cancel(cid)

    @r.post(WEB + "/checks/{cid}/template")
    def template(cid: str, body: dict) -> dict:
        """Запускает новую итерацию с явной редакцией."""
        require(
            set(body) == {"file_id", "template_version_id", "revision"}, "Проверьте параметры бланка"
        )
        return service.switch(cid, body["file_id"], body["template_version_id"], body["revision"])

    @r.patch(WEB + "/checks/{cid}/decisions")
    def decisions(cid: str, body: dict) -> dict:
        """Записывает только явные решения веб-клиента."""
        require(
            set(body) == {"revision", "accepted", "rejected", "deleted"}
            and all(
                isinstance(body[k], list) and all(type(x) is str for x in body[k])
                for k in ("accepted", "rejected", "deleted")
            ),
            "Неверный формат решений",
        )
        return service.decisions(cid, body)

    @r.get(WEB + "/checks/{cid}/files/{fid}/preview")
    def preview(cid: str, fid: str, side: str, revision: int, page: int = 0) -> Response:
        """Возвращает карту либо пиксели одного листа, без активного содержимого."""
        view = service.preview(cid, fid, side, revision, page)
        return JSONResponse(view) if type(view) is dict else Response(view, media_type="image/png")

    @r.get(WEB + "/templates")
    @r.get(WEB + "/templates/{tid}/versions")
    def versions(tid: str = "") -> dict:
        """Каталог без внутренних ref, путей и контрольных блоков."""
        with container.db.transaction() as repo:
            items = []
            for v in repo.versions():
                if tid and v["template_id"] != tid:
                    continue
                entry = {
                    k: v[k]
                    for k in (
                        "id",
                        "code",
                        "name",
                        "profile",
                        "revision",
                        "template_id",
                        "active",
                        "training",
                        "created",
                        "draft",
                        "rules",
                        "rule_id",
                    )
                }
                entry["filename"] = Path(v["source"]).name
                items.append(entry)
            return dict(
                versions=items,
                profiles=[p for p in NORMS if not p.startswith("DEMO")],
                events=repo.template_log(tid) if tid else [],
            )

    @r.post(WEB + "/templates")
    @r.post(WEB + "/templates/{tid}/versions")
    def add_template(
        file: UploadFile,
        tid: str = "",
        code: str = Form(""),
        name: str = Form(""),
        profile: str = Form(""),
    ) -> dict:
        """Загрузка всегда в черновик. Активация требует отдельного действия."""
        filename = file.filename or ""
        require(
            filename.lower().endswith(".docx")
            and Path(filename).name == filename
            and "\\" not in filename,
            "Нужен бланк DOCX",
            415,
        )
        if tid:
            with container.db.transaction() as repo:
                matches = [v for v in repo.versions() if v["template_id"] == tid]
            require(matches, "Нет такого бланка", 404)
            code, name = matches[0]["code"], matches[0]["name"]
        vid, new = container.catalog.add(
            file.file.read(cfg.max_file_mb * 1024**2 + 1),
            filename,
            code=code,
            name=name,
            profile=profile,
        )
        return dict(id=vid, new=new)

    @r.get(WEB + "/templates/versions/{vid}/download")
    def source(vid: str) -> Response:
        """Скачивание конкретной неизменяемой редакции."""
        with container.db.transaction() as repo:
            v = find_version(repo.versions(), vid)
        return binary(Path(v["source"]).name, container.files.read(v["key"], v["sha256"]))

    @r.post(WEB + "/templates/versions/{vid}/activate")
    def activate(vid: str, body: dict) -> dict:
        """Подтверждение редакции или разногласия норм из сети управления."""
        require(type(body.get("revision")) is int, "Нет номера редакции")
        container.catalog.change(vid, body["revision"], body.get("index"), body.get("choice"))
        return {"id": vid}

    return r
