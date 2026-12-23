# scripts/configure.py
"""Первичная настройка без перезаписи. Только явный интерактивный запрос выводит ключ."""

import ipaddress
import os
import secrets
import sys
from pathlib import Path


def setup(mode: str) -> None:
    """Создаёт минимальный закрытый файл только для нового стенда."""
    path = Path(".env")
    if path.exists():
        if path.is_symlink() or os.name != "nt" and path.stat().st_mode & 0o077:
            raise SystemExit("Требуются приватные права 600 у .env")
        if mode == "key":
            if not sys.stdout.isatty() or not sys.stdin.isatty() or os.getenv("CI"):
                raise SystemExit("Только интерактивный терминал")
            if input("Вывести ключ 1С на этот терминал? Введите ДА: ") == "ДА":
                print(
                    next(
                        x.split("=", 1)[1]
                        for x in path.read_text().splitlines()
                        if x.startswith("ONEC_API_KEY=")
                    )
                )
        return
    if mode not in ("local", "server"):
        raise SystemExit("Нет приватной конфигурации")
    keys = ["POSTGRES_PASSWORD", "ONEC_API_KEY", "CSRF_SECRET"]
    env = {}
    if mode == "server":
        addr = ipaddress.ip_address(sys.argv[2])
        net = ipaddress.ip_network(sys.argv[3])
        admin = ipaddress.ip_network(sys.argv[4])
        if not (addr.is_private and addr in net and net.is_private and admin.subnet_of(net)):
            raise SystemExit("Нужна частная сеть")
        env.update(MODE=mode, BIND_IP=addr, WEB_CIDR=net, MANAGE_CIDR=admin)
        keys.append("RABBITMQ_PASSWORD")
    if os.name != "nt":
        env.update(APP_UID=os.getuid(), APP_GID=os.getgid())
    env.update({k: secrets.token_hex(32) for k in keys})
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as out:
        for k, v in env.items():
            out.write(f"{k}={v}\n")


if __name__ == "__main__":
    setup(sys.argv[1])
