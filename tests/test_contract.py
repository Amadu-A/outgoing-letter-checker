# tests/test_contract.py
"""Проверка фактических URL, схемы, разделения транспорта и заголовков."""

import secrets

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.domain.core import Problem
from app.presentation.contract import SPEC, TYPES, validate


@pytest.fixture
def client(monkeypatch):
    """Заменяет секреты только в процессе теста, соединения с БД нет."""
    for k in ("ONEC_API_KEY", "CSRF_SECRET", "POSTGRES_PASSWORD", "RABBITMQ_PASSWORD"):
        monkeypatch.setenv(k, secrets.token_hex(32))
    from app.main import api

    with TestClient(api) as client:
        yield client


def test_schema(client):
    """Swagger доступен анонимно, каждая из четырёх операций требует ключ."""
    assert client.get("/openapi.json").json() == SPEC
    ids = set()
    for path, methods in SPEC["paths"].items():
        for method, op in methods.items():
            ids.add(op["operationId"])
            r = client.request(method, path.format(check_id="id", file_id="f"))
            assert r.status_code == 401
            validate(r.json(), "Error")
    assert ids == {"createCheck", "applyCheck", "getCheck", "downloadResult"}
    assert (
        client.get("/docs").status_code
        == client.get("/swagger/swagger-ui-bundle.js").status_code
        == 200
    )
    assert client.get("/").status_code == 200
    assert Settings().onec_api_key.get_secret_value() not in client.get("/").text


def test_static_assets(client):
    """Стили и скрипты доступны, соседний каталог печати закрыт целиком."""
    for asset in ("css/style.css", "js/upload.js"):
        assert client.get("/static/" + asset).status_code == 200
    for filename in ("README.md", "Arial.TTF", "tahoma.ttf", "NOTICE-Arial.txt"):
        url = "/static/fonts/" + filename
        assert client.get(url).status_code == client.head(url).status_code == 404


def test_browser_guard(client):
    """Технический ключ не отменяет проверку Origin и CSRF."""
    path = "/ui-api/v1/checks"
    assert client.post(path).status_code == 403
    client.get("/")
    h = {"Origin": "http://testserver", "X-CSRF-Token": client.cookies["letter_csrf"]}
    assert client.post(path, headers=h).status_code == 422
    assert client.post(path, headers=dict(h, Origin="http://example.invalid")).status_code == 403


def test_metadata():
    """Проверка nullable и запрет произвольных полей."""
    data = TYPES["Metadata"]["example"].copy()
    data["card"] = dict(is_court=None)
    validate(data, "Metadata")
    with pytest.raises(Problem):
        validate(dict(data, extra=True), "Metadata")
    with pytest.raises(Problem):
        validate(dict(data, card=dict(date="2024-02-31")), "Metadata")


def test_secrets():
    """Пустые ключи запрещены независимо от режима."""
    with pytest.raises(ValueError):
        Settings(onec_api_key="").validate_secrets()


def test_examples():
    """Готовые примеры обоих POST и двух исходов GET соответствуют контракту."""
    for path in SPEC["paths"].values():
        for op in path.values():
            if op["operationId"] == "downloadResult":
                continue
            code = "200" if op["operationId"] == "getCheck" else "202"
            body = op["responses"][code]["content"]["application/json"]
            if code == "202":
                validate(body["example"], "Receipt")
            else:
                for example in body["examples"].values():
                    validate(example["value"], "Check")
