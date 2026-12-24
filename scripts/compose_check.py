# scripts/compose_check.py
"""Проверка интерполяции двух режимов в памяти. Секреты и вывод config не печатаются."""

import json
import os
import secrets
import subprocess
from pathlib import Path


def check() -> None:
    """Изолирует секреты теста, убеждается в отсутствии открытой БД и двойного порта."""
    for mode in ("local", "server"):
        env = {**os.environ, "MODE": mode}
        for name in ("ONEC_API_KEY", "CSRF_SECRET", "POSTGRES_PASSWORD", "RABBITMQ_PASSWORD"):
            env[name] = secrets.token_hex(32)
        cmd = ["docker", "compose", "--env-file", ".env.example"]
        if Path(".env").exists():
            cmd += ["--env-file", ".env"]
        cmd += ["-f", "compose.yaml"]
        if mode == "server":
            cmd += ["-f", "compose.server.yaml"]
        cmd += ["--profile", "tools", "config"]
        subprocess.run(cmd + ["--quiet"], check=True, env=env)
        cfg = json.loads(subprocess.check_output(cmd + ["--format", "json"], env=env))
        services = cfg["services"]
        if [k for k, s in services.items() if s.get("ports")] != ["web"]:
            raise SystemExit("Недопустимая публикация")
        worker = services["worker"]
        for service in ("api", "worker", "tools"):
            fonts = [
                v
                for v in services[service]["volumes"]
                if v["target"] == "/usr/local/share/fonts/outgoing-letter-checker"
            ]
            if (
                len(fonts) != 1
                or not fonts[0].get("read_only")
                or fonts[0]["type"] != "bind"
                or Path(fonts[0]["source"]).resolve() != Path("app/static/fonts").resolve()
            ):
                raise SystemExit("Для печати необходим каталог шрифтов только для чтения")
        if ("shared" in worker["networks"]) != (mode == "server") or "private" not in worker[
            "networks"
        ]:
            raise SystemExit("Ошибка сети worker")
        if worker["environment"]["ONEC_API_KEY"] != env["ONEC_API_KEY"]:
            raise SystemExit("Ошибка интерполяции")
        print(mode, "compose OK")


if __name__ == "__main__":
    check()
