# app/infra/database.py
"""PostgreSQL. Блокировки строк сериализуют изменения, аренда защищает от поздней доставки."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.config import Settings
from app.domain.core import canonical, digest, require, uid


class Database:
    """Создаёт короткую транзакцию на операцию, не держит соединение во время рендера."""

    def __init__(self, cfg: Settings):
        """Сохраняет параметры только для открытия подключений."""
        self.cfg = cfg

    @contextmanager
    def transaction(self) -> Iterator["Repository"]:
        """Откатывает изменения, включая постановку задачи, при любой ошибке."""
        c = self.cfg
        with psycopg.connect(
            host=c.postgres_host,
            user=c.postgres_user,
            password=c.postgres_password.get_secret_value(),
            port=c.postgres_port,
            dbname=c.postgres_db,
            connect_timeout=4,
            row_factory=dict_row,
            options="-c lock_timeout=15000 -c statement_timeout=30000",
        ) as db:
            yield Repository(db)

    def migrate(self) -> None:
        """Применяет только новые миграции с проверкой неизменности применённых."""
        with self.transaction() as repo:
            repo.lock("migration")
            db = repo.db
            db.execute(
                "CREATE TABLE IF NOT EXISTS migrations (name text primary key, sha text not null)"
            )
            for p in sorted(Path(__file__).parent.glob("[0-9]*.sql")):
                script = p.read_text("utf-8")
                sha = digest(script.encode())
                old = db.execute("SELECT sha FROM migrations WHERE name=%s", (p.name,)).fetchone()
                if old:
                    require(old["sha"] == sha, "Изменена применённая миграция")
                else:
                    db.execute(script)
                    db.execute("INSERT INTO migrations VALUES(%s,%s)", (p.name, sha))


class Repository:
    """Операции с каталогом, снимками, идемпотентностью и очередью в текущей транзакции."""

    def __init__(self, db: psycopg.Connection):
        """Принимает открытое соединение без права самостоятельного commit."""
        self.db = db

    def lock(self, key: str) -> None:
        """Сериализует создание ещё не существующего ключа."""
        self.db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))

    def versions(self) -> list[dict]:
        """Текущие наборы правил для всех бинарных редакций одним запросом."""
        rows = self.db.execute("""SELECT v.payload, t.revision,t.active=v.id AS active,v.created,r.id,r.rules,r.draft
         FROM versions v JOIN templates t ON t.id=v.template
         JOIN LATERAL (SELECT * FROM rule_sets WHERE version=v.id ORDER BY created DESC LIMIT 1) r ON true
         ORDER BY v.created,v.id""").fetchall()
        return [
            dict(
                row["payload"],
                active=bool(row["active"]),
                revision=row["revision"],
                created=row["created"].isoformat(),
                rule_id=row["id"],
                rules=row["rules"],
                draft=row["draft"],
            )
            for row in rows
        ]

    def prepare(self, v: dict) -> str | None:
        """Находит существующую пару организация-хеш или выделяет ID логического бланка."""
        code = v["code"]
        self.lock("org/" + code)
        self.db.execute(
            "INSERT INTO organizations VALUES(%s,%s,%s) ON CONFLICT DO NOTHING",
            (code, v["name"], Jsonb(v["aliases"])),
        )
        # Повтор после сбоя между записью файла и фиксацией транзакции использует тот же путь.
        logical_id = canonical(["template", code])[:32]
        self.db.execute(
            "INSERT INTO templates(id,code) VALUES(%s,%s) ON CONFLICT DO NOTHING", (logical_id, code)
        )
        t = self.db.execute("SELECT id FROM templates WHERE code=%s FOR UPDATE", (code,)).fetchone()
        v["template_id"] = t["id"]
        v["id"] = canonical(["version", t["id"], v["sha256"]])[:32]
        row = self.db.execute(
            "SELECT id FROM versions WHERE template=%s AND sha=%s", (t["id"], v["sha256"])
        ).fetchone()
        return row["id"] if row else None

    def insert_version(self, v: dict, audit: dict) -> None:
        """Фиксирует оригинал, отчёт и первую редакцию правил совместно."""
        self.db.execute(
            "INSERT INTO versions(id,template,sha,payload,audit) VALUES(%s,%s,%s,%s,%s)",
            (v["id"], v["template_id"], v["sha256"], Jsonb(v), Jsonb(audit)),
        )
        self.change_rules(v, "Импорт", {}, v["draft"])
        if v["active"]:
            self.db.execute(
                "UPDATE templates SET active=%s WHERE id=%s AND active IS NULL",
                (v["id"], v["template_id"]),
            )

    def change_rules(self, v: dict, action: str, detail: dict, draft: bool) -> None:
        """Добавляет событие и снимок, не меняет исторические наборы."""
        if action != "Активация":
            self.db.execute(
                "INSERT INTO rule_sets(id,version,rules,draft) VALUES(%s,%s,%s,%s)",
                (uid(), v["id"], Jsonb(v["rules"]), draft),
            )
        if action == "Активация":
            self.db.execute("UPDATE templates SET active=%s WHERE id=%s", (v["id"], v["template_id"]))
        self.db.execute("UPDATE templates SET revision=revision+1 WHERE id=%s", (v["template_id"],))
        self.db.execute(
            "INSERT INTO template_events(version,action,detail) VALUES(%s,%s,%s)",
            (v["id"], action, Jsonb(detail)),
        )

    def template_log(self, tid: str) -> list[dict]:
        """История правил и повторных активаций бланка."""
        return self.db.execute(
            "SELECT version,action,detail,e.created::text FROM template_events e JOIN versions v ON v.id=e.version WHERE template=%s ORDER BY e.id DESC",
            (tid,),
        ).fetchall()

    def receipt(
        self, client: str, operation: str, key: str, fingerprint: str, response: dict | None = None
    ) -> dict | None:
        """Проверяет повтор до сверки версии и сохраняет исходный ответ 202."""
        args = (client, operation, key)
        if response:
            self.db.execute(
                "INSERT INTO receipts VALUES(%s,%s,%s,%s,%s)", (*args, fingerprint, Jsonb(response))
            )
            return response
        self.lock("/".join(args))
        row = self.db.execute(
            "SELECT fingerprint,response FROM receipts WHERE client=%s AND operation=%s AND key=%s",
            args,
        ).fetchone()
        if row:
            require(row["fingerprint"] == fingerprint, "Ключ использован с другим телом", 409)
            return row["response"]
        return None

    def get(self, cid: str, lock: bool = False) -> dict:
        """Читает согласованный снимок, по запросу удерживает блокировку строки."""
        row = self.db.execute(
            "SELECT payload FROM checks WHERE id=%s" + (" FOR UPDATE" if lock else ""), (cid,)
        ).fetchone()
        require(row, "Проверка не найдена", 404)
        return row["payload"]

    def save(self, c: dict, action: str = "", detail: dict | None = None) -> None:
        """Фиксирует снимок и при необходимости событие журнала."""
        self.db.execute(
            """INSERT INTO checks(id,document,payload,expires) VALUES(%s,%s,%s,%s)
          ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,expires=excluded.expires""",
            (
                c["check_id"],
                c["document_id"],
                Jsonb(c),
                None if c.get("expired") else c.get("expires_at"),
            ),
        )
        if action:
            event = dict(action=action, revision=c["revision"], detail=detail or {})
            self.db.execute(
                "INSERT INTO events(check_id,detail) VALUES(%s,%s)", (c["check_id"], Jsonb(event))
            )

    def log(self, cid: str) -> list[dict]:
        """События решений, применения и истечения срока."""
        return self.db.execute(
            "SELECT created::text,detail FROM events WHERE check_id=%s ORDER BY id", (cid,)
        ).fetchall()

    def history(
        self, doc: str = "", query: str = "", code: str = "", days: int = 0, page: int = 1
    ) -> list[dict]:
        """Фильтрует до пагинации, не извлекает фрагменты писем."""
        return self.db.execute(
            """SELECT id AS check_id,document AS document_id,created::text AS created_at,
         payload->>'state' AS state,payload->'iteration' AS iteration,payload->'expired' AS expired,
         (SELECT jsonb_agg(jsonb_build_object('name',f->'name','org',f->'org','coverage',f->'coverage',
         'count',jsonb_array_length(f->'issues'))) FROM jsonb_array_elements(payload->'files') f) AS files,
         count(*) OVER() AS total FROM checks WHERE (%s='' OR document=%s)
         AND (%s=0 OR created>=now()-make_interval(days=>%s))
         AND EXISTS (SELECT 1 FROM jsonb_array_elements(payload->'files') f WHERE
         (strpos(lower(f->>'name'),lower(%s))>0 OR strpos(lower(document),lower(%s))>0)
         AND (%s='' OR f->>'template_code'=%s))
         ORDER BY created DESC LIMIT %s OFFSET %s""",
            (doc, doc, days, days, query, query, code, code, 1000 if doc else 10, (page - 1) * 10),
        ).fetchall()

    def enqueue(self, c: dict, kind: str) -> None:
        """Одна задача на операцию данной ревизии в транзакции записи проверки."""
        self.db.execute(
            "INSERT INTO jobs(id,check_id,kind,revision) VALUES(%s,%s,%s,%s) ON CONFLICT DO NOTHING",
            (uid(), c["check_id"], kind, c["revision"]),
        )

    def outgoing(self) -> list[str]:
        """Выбирает непереданные и потерянные сообщения для повторной доставки."""
        rows = self.db.execute("""SELECT id FROM jobs WHERE NOT done AND available<=now()
         AND (lease IS NULL OR lease<now()) AND (sent IS NULL OR sent<now()-interval '2 minutes')
         ORDER BY available LIMIT 20 FOR UPDATE SKIP LOCKED""").fetchall()
        return [r["id"] for r in rows]

    def sent(self, jid: str) -> None:
        """Отмечает подтверждение публикации брокером."""
        self.db.execute("UPDATE jobs SET sent=now() WHERE id=%s", (jid,))

    def claim(self, seconds: int, jid: str = "") -> dict | None:
        """Атомарно арендует ровно одну готовую задачу с уникальным токеном."""
        return self.db.execute(
            """UPDATE jobs SET lease=now()+make_interval(secs=>%s),token=%s,attempts=attempts+1
        WHERE id=(SELECT id FROM jobs WHERE NOT done AND available<=now() AND (lease IS NULL OR lease<now())
        AND (%s='' OR id=%s) ORDER BY available LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *""",
            (seconds, uid(), jid, jid),
        ).fetchone()

    def leased(self, jid: str, token: str) -> dict | None:
        """Восстанавливает задачу в дочернем процессе только при действующей аренде."""
        return self.db.execute(
            "SELECT * FROM jobs WHERE id=%s AND token=%s AND lease>now() AND NOT done", (jid, token)
        ).fetchone()

    def renew(self, job: dict, seconds: int) -> bool:
        """Продлевает аренду только владельцу."""
        return (
            self.db.execute(
                "UPDATE jobs SET lease=now()+make_interval(secs=>%s) WHERE id=%s AND token=%s AND NOT done",
                (seconds, job["id"], job["token"]),
            ).rowcount
            == 1
        )

    def finish(self, job: dict, retry: int = 0) -> None:
        """Результат и завершение аренды атомарны. Повтор имеет задержку."""
        updated = self.db.execute(
            """UPDATE jobs SET done=%s,available=now()+make_interval(secs=>%s),lease=NULL,token=NULL,sent=NULL
        WHERE id=%s AND token=%s AND NOT done""",
            (retry == 0, retry, job["id"], job["token"]),
        )
        require(updated.rowcount == 1, "Аренда задания закончилась", 409)

    def expired(self) -> list[dict]:
        """Берёт только истёкшие записи без незавершённых заданий."""
        rows = self.db.execute("""SELECT payload FROM checks c WHERE expires<=now() AND NOT EXISTS
            (SELECT 1 FROM jobs WHERE check_id=c.id AND NOT done) LIMIT 10 FOR UPDATE SKIP LOCKED""").fetchall()
        return [r["payload"] for r in rows]

    def heartbeat(self) -> None:
        """Пульс единственного обработчика не создаёт постоянный поток записей."""
        self.db.execute(
            "INSERT INTO workers VALUES('worker',now()) ON CONFLICT(name) DO UPDATE SET seen=now()"
        )

    def alive(self) -> bool:
        """Проверяет свежесть связи обработчика с базой."""
        return bool(
            self.db.execute("SELECT 1 FROM workers WHERE seen>now()-interval '50 seconds'").fetchone()
        )
