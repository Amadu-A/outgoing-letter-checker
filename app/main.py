# app/main.py
"""Граница доверия HTTP. Ключ интеграции и браузерная защита не взаимозаменяемы."""

import hmac
import logging
import mimetypes
import secrets

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from swagger_ui_bundle import swagger_ui_path

from app.bootstrap import Container
from app.domain.core import Problem, require, uid
from app.presentation.routes import EXT, WEB, router


def error(status: int, msg: str) -> JSONResponse:
    """Единый ответ без содержимого документа и подробностей системной ошибки."""
    return JSONResponse(
        dict(code="HTTP_" + str(status), message=msg, request_id=uid(), retryable=status in (429, 503)),
        status,
    )


def mount_assets(app: FastAPI) -> None:
    """Публикует только ресурсы интерфейса. Шрифты печати остаются закрытыми."""
    mimetypes.add_type("font/woff2", ".woff2")
    for folder in ("css", "js", "fonts/web"):
        app.mount(f"/static/{folder}", StaticFiles(directory=f"app/static/{folder}"), name=folder)
    app.mount("/swagger", StaticFiles(directory=swagger_ui_path), name="swagger")

    @app.api_route("/static/favicon.svg", methods=["GET", "HEAD"], include_in_schema=False)
    def vector_icon() -> FileResponse:
        """Масштабируемый значок для вкладки."""
        return FileResponse("app/static/favicon.svg", media_type="image/svg+xml")

    @app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/static/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
    def legacy_icon() -> FileResponse:
        """Один ICO для ссылок в HTML и автоматических запросов браузера."""
        return FileResponse("app/static/favicon.ico", media_type="image/x-icon")


def create_app(container: Container) -> FastAPI:
    """Разделяет авторизацию до разбора тела и скрывает внутренние маршруты из Swagger."""
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    cfg = container.cfg
    mount_assets(app)
    app.include_router(router(container))

    def sign(token: str) -> str:
        """Подписывает только случайное значение браузерной сессии CSRF."""
        return (
            token
            + "."
            + hmac.digest(cfg.csrf_secret.get_secret_value().encode(), token.encode(), "sha256").hex()
        )

    @app.middleware("http")
    async def guard(req: Request, call_next):
        """Отсекает подмену источника, не передаёт ключ в HTML и исключает кеш ответов."""
        path = req.url.path
        cookie = req.cookies.get("letter_csrf", "")
        try:
            external = path.startswith(EXT + "/")
            req.state.client = "1c" if external else "web"
            if external:
                given = req.headers.get("X-API-Key", "")
                require(
                    hmac.compare_digest(given.encode(), cfg.onec_api_key.get_secret_value().encode()),
                    "Отсутствует или неверен ключ",
                    401,
                )
            if req.method not in ("GET", "HEAD"):
                if not external:
                    require(
                        path.startswith(WEB + "/")
                        and req.headers.get("origin") == str(req.base_url).rstrip("/"),
                        "Запрещённый источник",
                        403,
                    )
                    require(
                        cookie
                        and secrets.compare_digest(sign(cookie.split(".")[0]).encode(), cookie.encode())
                        and secrets.compare_digest(
                            req.headers.get("X-CSRF-Token", "").encode(), cookie.encode()
                        ),
                        "Обновите страницу для подтверждения запроса",
                        403,
                    )
                limit = (
                    (cfg.max_batch_mb + 2) * 1024**2
                    if "multipart/" in req.headers.get("content-type", "")
                    else 2 * 1024**2
                )
                require(
                    req.headers.get("content-length", "0").isdigit()
                    and int(req.headers.get("content-length", "0")) <= limit,
                    "Слишком большой запрос",
                    413,
                )
            res = await call_next(req)
            if (
                req.method == "GET"
                and res.headers.get("content-type", "").startswith("text/html")
                and path != "/docs"
            ):
                if not cookie or cookie != sign(cookie.split(".")[0]):
                    res.set_cookie(
                        "letter_csrf",
                        sign(secrets.token_hex(24)),
                        samesite="strict",
                        secure=req.url.scheme == "https",
                    )
        except Problem as ex:
            return error(ex.status, str(ex))
        except Exception as ex:
            logging.error("event=request_error type=%s", type(ex).__name__)
            return error(503, "Сервис временно недоступен")
        res.headers["Cache-Control"] = "no-store"
        res.headers["X-Content-Type-Options"] = "nosniff"
        res.headers["Referrer-Policy"] = "no-referrer"
        res.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'; style-src 'self' 'unsafe-inline'; img-src 'self' data:"
        )
        return res

    @app.exception_handler(Problem)
    async def reject(req: Request, ex: Problem):
        """Преобразует ожидаемую предметную ошибку."""
        return error(ex.status, str(ex))

    @app.exception_handler(HTTPException)
    @app.exception_handler(RequestValidationError)
    async def invalid(req: Request, ex: Exception):
        """Ошибки transport без исходных значений запроса."""
        return error(getattr(ex, "status_code", 422), "Некорректный запрос или ресурс не найден")

    return app


api = create_app(Container())
