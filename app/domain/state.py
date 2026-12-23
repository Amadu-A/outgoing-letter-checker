# app/domain/state.py
"""Переходы состояний и проверки снимка перед экспортом."""

from datetime import UTC, datetime, timedelta

from app.domain.core import canonical, now, require, uid


def file_by_id(c: dict, fid: str) -> dict:
    """Файл принадлежит именно запрошенной попытке."""
    f = next((x for x in c["files"] if x["file_id"] == fid), None)
    require(f, "Файл не найден", 404)
    return f


def valid_time(c: dict) -> None:
    """Физическое удаление может отставать от окончания доступности."""
    require(
        not c.get("expired")
        and (not c.get("expires_at") or datetime.fromisoformat(c["expires_at"]) > datetime.now(UTC)),
        "Срок хранения файла истёк",
        410,
    )


def expiry(c: dict, hours: int) -> None:
    """Один срок для всех файлов завершённой операции."""
    c["expires_at"] = (datetime.now(UTC) + timedelta(hours=hours)).isoformat()
    for f in c["files"]:
        f["expires_at"] = c["expires_at"]


def initial(meta: dict, client: str, operation: tuple = ()) -> dict:
    """Создаёт независимую попытку и закрытый снимок карточки."""
    # При откате БД после записи файла повтор с тем же телом находит исходный объект.
    cid = canonical(operation)[:32] if operation else uid()
    return dict(
        check_id=cid,
        document_id=meta["document_id"],
        iteration=meta["iteration"],
        initiator=meta["initiator"] if client == "1c" else "Веб",
        client=client,
        card=meta["card"],
        card_revision=meta["card_revision"],
        document_type=meta.get("document_type", "outgoing_letter"),
        state="queued",
        revision=1,
        progress=0,
        files=[],
        created_at=now(),
        summary_url="/checks/" + cid,
    )


def receipt(c: dict) -> dict:
    """Короткий ответ для повторов после сетевой ошибки."""
    return {k: c[k] for k in ("check_id", "revision", "state")}


def versions(files: list[dict]) -> list[dict]:
    """Снимок версии и факта подписи для сверки состава без зависимости от имён."""
    return [{k: f[k] for k in ("file_id", "version_id", "signed")} for f in files]


def editable_check(c: dict, rev: int, states: tuple = ("reviewed",)) -> None:
    """Устаревший редактор не может изменить даже ещё доступный оригинал."""
    valid_time(c)
    require(
        c["revision"] == rev and c["state"] in states and not c.get("successor"),
        "Состояние изменилось. Обновите сводку",
        409,
    )


def choices(c: dict, body: dict, partial: bool = False) -> dict:
    """Проверяет все решения до изменения первого фрагмента."""
    lookup = {i["issue_id"]: (i, f) for f in c["files"] for i in f["issues"]}
    changes = {}
    for action in ("accepted", "rejected", "deleted"):
        for key in body[action]:
            require(key in lookup and key not in changes, "Неизвестный или повторный ID замечания")
            i, f = lookup[key]
            if action == "accepted":
                require(
                    i["can_apply"]
                    and i["edits"]
                    and not f["readonly"]
                    and not f["signed"]
                    and not f.get("signature_detected")
                    and f["ext"] == "docx",
                    "Это изменение нельзя применить",
                )
            changes[key] = action
    if not partial:
        for key in lookup:
            changes.setdefault(key, "undecided")
    return changes


def decide(c: dict, changes: dict, actor: str) -> None:
    """Неперечисленные предложения не переходят в экспорт."""
    for f in c["files"]:
        for i in f["issues"]:
            if i["issue_id"] in changes:
                action = changes[i["issue_id"]]
                i.update(selected=action == "accepted", decision=action, actor=actor)


def apply_plan(c: dict, body: dict, actor: str) -> dict:
    """Фиксирует весь набор. Повтор после сбоя ограничивается только ошибочными файлами."""
    editable_check(c, body["revision"], ("reviewed", "partial"))
    require(
        body["files"] == versions(c["files"]) and body["card_revision"] == c["card_revision"],
        "Изменены карточка, подпись или версии файлов",
        409,
    )
    require(
        not c.get("preview_pending") and not c.get("preview_error"),
        "Дождитесь актуального предпросмотра",
        409,
    )
    changes = choices(c, body)
    retry = body.get("retry_file_ids", [])
    if c["state"] == "partial":
        failed = {f["file_id"] for f in c["files"] if f["result_state"] == "failed"}
        require(
            retry
            and set(retry) <= failed
            and len(set(retry)) == len(retry)
            and c["choice_hash"] == canonical(changes),
            "Повторите только ошибочные файлы с прежними решениями",
            409,
        )
    else:
        require(not retry, "Первое сохранение не может быть повтором", 409)
    decide(c, changes, actor)
    c.update(
        state="applying",
        actor=actor,
        revision=c["revision"] + 1,
        choice_hash=canonical(changes),
        progress=0,
        expires_at=None,
    )
    for f in c["files"]:
        if retry and f["file_id"] not in retry:
            continue
        if any(i["selected"] for i in f["issues"]):
            f.update(result_state="pending")
            f.pop("result_error", None)
        elif f.get("before"):
            f["after"] = f["before"]
    return changes
