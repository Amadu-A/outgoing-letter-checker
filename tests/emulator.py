# tests/emulator.py
"""Клиент четырёх операций 1С для синтетической проверки. Не изменяет запись в 1С."""

import hashlib
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from io import BytesIO
from uuid import uuid4
from zipfile import ZipFile

import httpx

from app.config import Settings
from app.infra.demo import samples
from app.presentation.contract import validate


def exercise(url: str, total: int = 8, empty: bool = False) -> None:
    """Прогоняет загрузку, проверку повторов и устаревшей карточки, гонку apply и скачивание."""
    start = time.monotonic()
    if httpx.URL(url).host != "127.0.0.1":
        raise ValueError("Запускайте эмулятор рядом с API, используйте адрес 127.0.0.1")
    client = httpx.Client(base_url=url, timeout=60, trust_env=False)
    assert client.get("/api/v1/checks/none").status_code == 401
    client.headers["X-API-Key"] = Settings().onec_api_key.get_secret_value()
    docs = list(samples().items())[:total]
    if total == 8:
        docs[-1] = (docs[0][0], docs[-1][1])
    files = [
        dict(file_id=f"F{i}", version_id="1", name=name, signed=i == 7)
        for i, (name, _) in enumerate(docs)
    ]
    if Settings().mode == "server":
        files[0]["template_code"] = "НТ"
    meta = dict(
        document_id="qa-" + uuid4().hex,
        card_revision="17",
        iteration=1,
        initiator="QA",
        card=dict(is_court=False, addressee="Образцов И. С."),
        files=files,
    )
    multipart = [("files", (n, b, "application/octet-stream")) for n, b in docs]
    headers = {"Idempotency-Key": str(uuid4())}

    def send() -> httpx.Response:
        """Каждый повтор получает новую границу multipart."""
        return client.post(
            "/api/v1/checks",
            headers=headers,
            data={"metadata": json.dumps(meta, ensure_ascii=False)},
            files=multipart,
        )

    r = send()
    assert r.status_code == 202, (r.status_code, r.text[:200])
    response = validate(r.json(), "Receipt")
    assert send().json() == response
    meta["iteration"] = 2
    assert send().status_code == 409
    meta["iteration"] = 1
    base = "/api/v1/checks/" + response["check_id"]
    print("202", response["check_id"], flush=True)

    def status() -> dict:
        """Уважает Retry-After и прекращает ожидание по конечному таймауту."""
        while time.monotonic() - start < 600:
            r = client.get(base)
            c = validate(r.raise_for_status().json(), "Check")
            if c["state"] not in ("queued", "running", "applying"):
                return c
            time.sleep(int(r.headers.get("Retry-After", "2")))
        raise TimeoutError

    c = status()
    assert c["state"] == "reviewed" and len(c["files"]) == total
    assert send().json() == response
    print([(f["coverage"], len(f["issues"]), f.get("reason", "")[:55]) for f in c["files"]], flush=True)
    if total == 8:
        assert c["files"][6]["coverage"] == "failed" and c["files"][6]["reason"]
        assert all(not i["can_apply"] for f in c["files"][5:] for i in f["issues"])
    yes, no = [], []
    for f in c["files"]:
        for item in f["issues"]:
            (yes if item["can_apply"] and not empty else no).append(item["issue_id"])
    payload = dict(
        files=[{k: f[k] for k in ("file_id", "version_id", "signed")} for f in files],
        revision=c["revision"],
        actor="QA",
        card_revision="17",
        accepted=yes,
        rejected=no,
        deleted=[],
    )

    def apply(data: dict, h: str = "") -> httpx.Response:
        """Отдельный ключ для новой операции."""
        return client.post(base + "/apply", json=data, headers={"Idempotency-Key": h or str(uuid4())})

    assert apply(dict(payload, card_revision="18")).status_code == 409
    assert apply(dict(payload, accepted=["unknown"])).status_code == 422
    if no and not empty:
        assert apply(dict(payload, accepted=[no[0]], rejected=[])).status_code == 422
    assert client.get(base + "/files/other/result").status_code == 404
    assert client.get(base + "/files/F0/result").status_code == 409
    keys = [str(uuid4()), str(uuid4())]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda h: apply(payload, h), keys))
    assert sorted(r.status_code for r in results) == [202, 409]
    idx = next(i for i, v in enumerate(results) if v.status_code == 202)
    final = status()
    assert apply(payload, keys[idx]).json() == results[idx].json()
    assert final["state"] == "completed"
    count = 0
    for f in final["files"]:
        if f["result_state"] != "ready":
            continue
        r = client.get(base + "/files/" + f["file_id"] + "/result").raise_for_status()
        assert hashlib.sha256(r.content).hexdigest() == f["result_sha256"] and f["change_summary"]
        assert datetime.fromisoformat(f["expires_at"]).tzinfo
        assert "filename*" in r.headers["content-disposition"]
        with ZipFile(BytesIO(r.content)) as archive:
            assert archive.testzip() is None
        count += 1
    assert count == 0 if empty else count > 0
    print("completed", total, "ready", count, "seconds", round(time.monotonic() - start, 2))
    client.close()


if __name__ == "__main__":
    exercise(sys.argv[1], int(sys.argv[2]), "empty" in sys.argv)
