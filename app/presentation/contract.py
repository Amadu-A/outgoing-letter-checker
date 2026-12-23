# app/presentation/contract.py
"""Валидация входа и закрытая проекция ответа непосредственно из опубликованной схемы."""

import json
import re
from copy import deepcopy
from datetime import date
from pathlib import Path
from uuid import UUID

import yaml
from fastapi import Request
from jsonschema import Draft7Validator
from starlette.datastructures import UploadFile

from app.config import Settings
from app.domain.core import Problem, require

SPEC = yaml.safe_load(Path("docs/openapi-1c.yaml").read_text("utf8"))
TYPES = SPEC["components"]["schemas"]
VALIDATION = deepcopy(SPEC)
VALIDATION["components"]["schemas"]["Card"]["properties"]["is_court"]["type"] = ["boolean", "null"]


def parse(data: bytes | str) -> dict:
    """Отсекает не-JSON и недопустимые управляющие символы PostgreSQL."""
    try:
        obj = json.loads(data)
        require(type(obj) is dict and "\\u0000" not in json.dumps(obj), "Неверное тело запроса")
        return obj
    except (ValueError, TypeError, RecursionError) as err:
        raise Problem("Ожидался JSON в UTF-8", 400) from err


def validate(data: dict, name: str) -> dict:
    """Ограничивает поля по контракту. В ошибке отсутствует содержимое документа."""
    schema = {"components": VALIDATION["components"], "$ref": "#/components/schemas/" + name}
    error = next(Draft7Validator(schema).iter_errors(data), None)
    if error:
        path = ".".join(str(x) for x in error.absolute_path)
        raise Problem("Проверьте поля " + name + " " + path[:80])
    if name == "Metadata":
        for key in ("date", "approval_date"):
            if key in data["card"]:
                stamp = data["card"][key]
                try:
                    require(date.fromisoformat(stamp).isoformat() == stamp, "Требуется дата ISO")
                except ValueError as exc:
                    raise Problem("Некорректная дата карточки") from exc
        for f in data["files"]:
            require(
                not re.search(r"[/\\:\x00-\x1f\x7f]", f["name"])
                and re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", f["file_id"]),
                "Недопустимое имя файла или file_id",
            )
    return data


def key(req: Request) -> str:
    """Приводит заголовок повтора к единственной форме UUID."""
    try:
        return str(UUID(req.headers.get("Idempotency-Key", "")))
    except ValueError as exc:
        raise Problem("Нужен Idempotency-Key в формате UUID") from exc


def project(data: dict, name: str, extra: tuple = ()) -> dict:
    """Разрешает только публичные свойства DTO."""
    keys = set(TYPES[name]["properties"]).union(extra)
    return {k: v for k, v in data.items() if k in keys and v is not None}


def public(c: dict, web: bool = False) -> dict:
    """Не передаёт пути, содержимое архива, внутренние связи и инструкции редактирования."""
    result = project(
        c,
        "Check",
        ("card", "preview_pending", "preview_error", "successor", "expired", "expires_at")
        if web
        else (),
    )
    result["files"] = []
    for f in c["files"]:
        file = project(
            f,
            "FileResult",
            (
                "org",
                "basis",
                "explicit",
                "external_form",
                "operations",
                "readonly",
                "pages",
                "matched",
                "rule_id",
                "sha256",
                "signature_detected",
            )
            if web
            else (),
        )
        file["issues"] = [
            project(
                i,
                "Issue",
                ("title", "actor", "property", "unit", "fact_source", "rule_source") if web else (),
            )
            for i in f["issues"]
        ]
        result["files"].append(file)
    return result


async def uploads(req: Request, cfg: Settings, web: bool) -> tuple:
    """Сохраняет порядок multipart и проверяет лимиты до чтения во внутреннюю память."""
    async with req.form(max_files=cfg.max_files + 1, max_fields=4, max_part_size=1024**2) as form:
        allowed = {"metadata", "files", "template_version_id"} if web else {"metadata", "files"}
        require(
            set(form) <= allowed
            and len(form.getlist("metadata")) == 1
            and type(form.get("metadata")) is str,
            "Нужна текстовая часть metadata",
        )
        meta = validate(parse(form["metadata"]), "Metadata")
        files = form.getlist("files")
        require(len(files) <= cfg.max_files, "Слишком много файлов", 413)
        require(len(files) == len(meta["files"]), "Количество файлов не соответствует карточке")
        require(
            sum(x.size or 0 for x in files if isinstance(x, UploadFile)) <= cfg.max_batch_mb * 1024**2,
            "Слишком большой комплект",
            413,
        )
        raw = []
        for item, part in zip(meta["files"], files, strict=True):
            require(
                isinstance(part, UploadFile) and part.filename == item["name"],
                "Проверьте имена и порядок двоичных частей",
            )
            require(part.size and part.size <= cfg.max_file_mb * 1024**2, "Неверный размер файла", 413)
            raw.append(await part.read())
        vid = form.get("template_version_id", "")
        require(isinstance(vid, str), "Неверная версия шаблона")
        return meta, raw, vid
