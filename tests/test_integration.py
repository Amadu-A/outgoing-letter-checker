# tests/test_integration.py
"""Интеграция с отдельным временным PostgreSQL. Рабочие схемы не используются."""

import os
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pymupdf as pdf
import pytest
from fastapi.testclient import TestClient

from app.bootstrap import Container
from app.config import Settings
from app.domain.core import Problem, uid
from app.domain.state import versions
from app.infra.database import Repository
from app.infra.demo import letter
from app.infra.documents import Engine
from app.infra.printing import Printout
from app.infra.word import Word
from app.worker import complete

pytestmark = pytest.mark.skipif(
    os.getenv("POSTGRES_HOST") != "test-db", reason="Выделенная БД запускается scripts/test.sh"
)


def setup(tmp_path: Path) -> Container:
    """Конфигурирует тестовый контур, не допускает подключения к рабочей базе."""
    cfg = Settings()
    assert cfg.postgres_host == "test-db" and cfg.postgres_db == "letters_test" and cfg.mode == "local"
    app = Container(cfg, tmp_path)
    app.db.migrate()
    app.db.migrate()
    return app


def process(app: Container) -> dict:
    """Выполняет одно задание без тестового RabbitMQ."""
    with app.db.transaction() as repo:
        job = repo.claim(90)
    assert job
    app.tasks.process(job)
    complete(app, job, True)
    with app.db.transaction() as repo:
        assert repo.claim(90, job["id"]) is None
    return app.service.get(job["check_id"])


def metadata() -> dict:
    """Синтетическая карточка с одним DOCX."""
    return dict(
        document_id=uid(),
        card_revision="17",
        iteration=1,
        initiator="U1",
        card={"is_court": False},
        files=[dict(file_id="A", version_id="2", signed=False, name="Без имени.docx")],
    )


def test_version_and_restart(tmp_path):
    """Проверяет конкурентный импорт, ревизии, перезапуск, повтор POST и очистку."""
    app = setup(tmp_path)
    original = letter(1, False)

    def register(_):
        """Параллельный клиент с тем же оригиналом."""
        return app.catalog.add(
            original, "a.docx", code="D1", name="Учебный маяк", profile="DEMO-1", training=True
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(register, range(2)))
    assert a[0] == b[0] and sum([a[1], b[1]]) <= 1
    other = app.catalog.add(
        letter(2, False), "b.docx", code="D2", name="Учебная орбита", profile="DEMO-2", training=True
    )[0]
    meta = metadata()
    raw = letter()
    key = uid()
    first = app.service.create(meta, [raw], key, "1c", a[0])
    c = process(app)
    assert c["state"] == "reviewed"
    app = Container(app.cfg, tmp_path)
    assert app.service.create(meta, [raw], key, "1c", a[0]) == first
    with pytest.raises(Problem):
        app.service.create(meta, [letter(2)], key, "1c", a[0])
    cid = c["check_id"]
    f = c["files"][0]
    item = next(i for i in f["issues"] if i["kind"] == "text")
    body = dict(revision=c["revision"], accepted=[], rejected=[item["issue_id"]], deleted=[])
    app.service.decisions(cid, body)
    with pytest.raises(Problem):
        app.service.decisions(cid, body)
    body.update(revision=body["revision"] + 1, accepted=body["rejected"], rejected=[])
    app.service.decisions(cid, body)
    assert process(app)["preview_pending"]
    assert not process(app)["preview_pending"]
    new = app.service.switch(cid, "A", other, body["revision"] + 1)
    result = process(app)
    assert result["check_id"] == new["check_id"] and result["iteration"] == 2
    assert result["card"] == c["card"] and result["files"][0]["template_version_id"] == other
    assert app.service.get(cid)["files"][0]["template_version_id"] == a[0]
    with pytest.raises(Problem):
        app.service.decisions(cid, body)
    vf = result["files"][0]
    assert any(i["title"] == "Бланк отправителя" and i["selected"] for i in vf["issues"])
    apply = dict(
        actor="U1",
        revision=result["revision"],
        card_revision="17",
        files=versions(result["files"]),
        accepted=[i["issue_id"] for i in vf["issues"] if i["selected"]],
        rejected=[],
        deleted=[],
    )
    app.service.apply(result["check_id"], apply, uid(), "1c")
    saved = process(app)
    assert saved["state"] == "completed"
    content = app.service.download(saved["check_id"], "A")[1]
    assert "орбита" in Word(content, 10**7).fingerprint()["headers"][0]
    assert app.files.read(vf["original"]) == raw
    with app.db.transaction() as repo:
        saved["expires_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        repo.save(saved)
    app.service.expire()
    with pytest.raises(Problem) as ex:
        app.service.download(saved["check_id"], "A")
    assert ex.value.status == 410 and app.service.summary(saved["check_id"])["log"]
    assert not app.files.path(vf["original"]).exists()


def test_catalog_http(tmp_path):
    """Новая редакция не меняет готовую проверку даже после активации."""
    from app.main import create_app

    app = setup(tmp_path)
    with TestClient(create_app(app)) as client:
        base = "/ui-api/v1/templates"
        assert client.get("/").status_code == 200
        assert client.post(base).status_code == 403
        client.headers.update(
            {"Origin": "http://testserver", "X-CSRF-Token": client.cookies["letter_csrf"]}
        )
        args = dict(code="QA-HTTP", name="Проверка загрузки", profile="НТ")
        raw = letter(errors=False, pages=2)
        first = (
            client.post(base, data=args, files={"file": ("sample.docx", raw)}).raise_for_status().json()
        )
        assert first["new"]

        def find(vid):
            """Читает данные редакции из открытой части справочника."""
            return next(v for v in client.get(base).json()["versions"] if v["id"] == vid)

        def activate(vid):
            """Параметр версии защищает от параллельной активации."""
            url = base + "/versions/" + vid + "/activate"
            body = {"revision": find(vid)["revision"]}
            assert client.post(url, json=body).status_code == 200
            assert client.post(url, json=body).status_code == 409

        vid = first["id"]
        assert find(vid)["draft"]
        activate(vid)
        app.service.create(metadata(), [letter()], uid(), "1c", vid)
        c = process(app)
        url = base + "/" + find(vid)["template_id"] + "/versions"
        assert client.post(url, files={"file": ("bad.docx", b"bad")}).status_code == 415
        updated = letter(errors=True, pages=2)
        result = client.post(url, files={"file": ("update.docx", updated)}).raise_for_status().json()
        assert result["new"] and find(result["id"])["draft"]
        activate(result["id"])
        assert find(result["id"])["active"] and not find(vid)["active"]
        assert app.service.get(c["check_id"])["files"][0]["template_version_id"] == vid
        assert client.get(base + "/versions/" + vid + "/download").content == raw


def test_mixed_pdf():
    """Распознаёт только растровую страницу смешанного PDF."""
    with pdf.open() as doc:
        page = doc.new_page(width=400, height=150)
        page.insert_text((32, 90), "Test letter number 12345", fontsize=20)
        raster = page.get_pixmap(matrix=pdf.Matrix(2, 2)).tobytes()
        second = doc.new_page(width=400, height=150)
        second.insert_image(second.rect, stream=raster)
        view = Printout(doc.tobytes(), "pdf", Settings(), 2)
    assert any("12345" in b["text"] and not b["ocr"] and b["page"] == 1 for b in view.blocks)
    assert any("12345" in b["text"] and b["ocr"] and b["page"] == 2 for b in view.blocks)


def test_partial(tmp_path, monkeypatch):
    """Ошибка второго файла не создаёт ещё одну копию успешного при повторе."""
    from app.main import create_app

    app = setup(tmp_path)
    meta = metadata()
    meta["files"].append(dict(meta["files"][0], file_id="B"))
    app.service.create(meta, [letter(), letter()], uid(), "1c")
    c = process(app)
    cid = c["check_id"]
    body = dict(
        actor="QA",
        revision=c["revision"],
        card_revision="17",
        files=versions(c["files"]),
        accepted=[i["issue_id"] for f in c["files"] for i in f["issues"] if i["selected"]],
        rejected=[],
        deleted=[],
    )
    original = Engine.render
    client = TestClient(create_app(app))
    client.headers["X-API-Key"] = app.cfg.onec_api_key.get_secret_value()
    url = "/api/v1/checks/" + cid

    def apply_http(data):
        """Передаёт изменения через публичный API эмулятора."""
        return client.post(url + "/apply", json=data, headers={"Idempotency-Key": uid()})

    def flaky(self, f, data, save=False):
        """Моделирует локальный отказ печати одного вложения."""
        if f["file_id"] == "B" and save:
            raise Problem("Сбой печати")
        return original(self, f, data, save)

    with monkeypatch.context() as m:
        m.setattr(Engine, "render", flaky)
        assert apply_http(body).status_code == 202
        c = process(app)
    assert c["state"] == "partial"
    assert client.get(url).json()["state"] == "partial"
    assert client.get(url + "/files/A/result").status_code == 200
    assert client.get(url + "/files/B/result").status_code == 409
    sha = c["files"][0]["result_sha256"]
    retry = deepcopy(body)
    retry.update(revision=c["revision"], retry_file_ids=["B"])
    assert apply_http(dict(retry, accepted=[])).status_code == 409
    assert apply_http(retry).status_code == 202
    c = process(app)
    assert c["state"] == "completed" and sha == c["files"][0]["result_sha256"]
    assert client.get(url + "/files/B/result").status_code == 200
    with app.db.transaction() as repo:
        c["expires_at"] = (datetime.now(UTC) - timedelta(days=1)).isoformat()
        repo.save(c)
    app.service.expire()
    assert client.get(url + "/files/B/result").status_code == 410
    assert client.get(url).json()["files"][0]["result_state"] == "expired"
    client.close()


def test_retry_after_rollback(tmp_path, monkeypatch):
    """Сбой после записи DOCX откатывает БД. Повтор не оставляет лишних файлов."""
    app = setup(tmp_path)
    meta, raw, request = metadata(), letter(), uid()

    def broken(*args):
        """Имитация обрыва транзакции перед фиксацией."""
        raise OSError("Сбой транзакции")

    with monkeypatch.context() as m:
        m.setattr(Repository, "enqueue", broken)
        m.setattr(Repository, "insert_version", broken)
        with pytest.raises(OSError):
            app.service.create(meta, [raw], request, "1c")
        with pytest.raises(OSError):
            app.catalog.add(raw, "v.docx", code="QA-ROLLBACK", profile="НТ")
    paths = set(tmp_path.rglob("*.docx"))
    assert len(paths) == 2
    response = app.service.create(meta, [raw], request, "1c")
    app.catalog.add(raw, "v.docx", code="QA-ROLLBACK", profile="НТ")
    assert set(tmp_path.rglob("*.docx")) == paths and all(p.read_bytes() == raw for p in paths)
    app.service.cancel(response["check_id"])
    assert process(app)["state"] == "cancelled"


def test_cancel(tmp_path):
    """Отмена до доставки делает запоздалое задание безвредным."""
    app = setup(tmp_path)
    r = app.service.create(metadata(), [letter()], uid(), "web")
    for _ in range(2):
        assert app.service.cancel(r["check_id"])["state"] == "cancelled"
    assert process(app)["state"] == "cancelled"
