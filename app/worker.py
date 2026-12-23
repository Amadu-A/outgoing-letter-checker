# app/worker.py
"""Ограниченный обработчик с арендой в PostgreSQL, подтверждениями и контролем времени."""

import logging
import subprocess
import sys
import time

from app.application.jobs import active
from app.bootstrap import Container
from app.domain.state import expiry
from app.infra.shared import VLM, Broker


def complete(app: Container, job: dict, success: bool) -> None:
    """Сбой временно освобождает задание либо фиксирует причину после исчерпания попыток."""
    with app.db.transaction() as repo:
        c = repo.get(job["check_id"], True)
        if not success and active(c, job):
            if job["attempts"] < app.cfg.job_attempts:
                repo.finish(job, min(60, 2 ** job["attempts"]))
                return
            reason = "Истекло время или исчерпаны попытки обработки"
            if job["kind"] == "preview":
                c.update(preview_pending=False, preview_error=reason)
            else:
                c.update(state="failed", reason=reason, revision=c["revision"] + 1)
                expiry(c, app.cfg.file_ttl_hours)
            repo.save(c, "Сбой")
        repo.finish(job)


def dispatch(app: Container, broker: Broker | None, job: dict) -> None:
    """Ограничивает время процесса. Поддерживает аренду и heartbeat во время печати."""
    started = time.monotonic()
    with subprocess.Popen([sys.executable, "-m", "app.worker", job["id"], job["token"]]) as proc:
        try:
            while proc.poll() is None:
                if broker:
                    broker.poll()
                if time.monotonic() - started > app.cfg.job_timeout:
                    break
                with app.db.transaction() as repo:
                    if not repo.renew(job, app.cfg.job_lease):
                        break
                    repo.heartbeat()
                try:
                    proc.wait(timeout=min(5, app.cfg.job_lease / 3))
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
    complete(app, job, proc.returncode == 0)


def serve(app: Container) -> None:
    """Источником заданий остаётся БД. Сервер получает только подтверждённые ID из AMQP."""
    broker = None
    next_health = next_gc = 0
    while True:
        try:
            now = time.monotonic()
            if now >= next_gc:
                app.service.expire()
                next_gc = now + 60
            if app.cfg.mode == "server" and broker is None:
                broker = Broker(app.cfg)
            if now >= next_health:
                ready = True
                if broker:
                    try:
                        ready = VLM(app.cfg).health()
                    except Exception:
                        ready = False
                if ready:
                    with app.db.transaction() as repo:
                        repo.heartbeat()
                else:
                    logging.warning("dependency=shared-vlm status=unavailable")
                next_health = now + 15
            if broker:
                with app.db.transaction() as repo:
                    for jid in repo.outgoing():
                        broker.send(jid)
                        repo.sent(jid)
                message = broker.take()
                if not message:
                    time.sleep(0.6)
                    continue
                jid, tag = message
            else:
                jid = ""
            with app.db.transaction() as repo:
                job = repo.claim(app.cfg.job_lease, jid)
            if job:
                logging.getLogger("letters").info(
                    "job=%s kind=%s delivery=%s", job["id"], job["kind"], app.cfg.mode
                )
                dispatch(app, broker, job)
            if broker:
                broker.ack(tag)
            elif not job:
                time.sleep(0.6)
        except Exception as exc:
            logging.warning("event=worker_unavailable type=%s", type(exc).__name__)
            if broker:
                try:
                    broker.close()
                except Exception:
                    pass
            broker = None
            time.sleep(5)


if __name__ == "__main__":
    app = Container()
    if len(sys.argv) == 3:
        with app.db.transaction() as repo:
            job = repo.leased(sys.argv[1], sys.argv[2])
        if job:
            try:
                app.tasks.process(job)
            except Exception as exc:
                logging.error("job=%s type=%s", job["id"], type(exc).__name__)
                sys.exit(1)
    else:
        serve(app)
