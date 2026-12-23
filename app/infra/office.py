# app/infra/office.py
"""Запуск LibreOffice с отключёнными сетевыми сокетами и отдельным профилем без макросов."""

import ctypes as ct
import errno
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from app.domain.core import Problem, require


class Compare(ct.Structure):
    """Фильтр аргумента системного вызова для libseccomp."""

    _fields_ = [("arg", ct.c_uint), ("op", ct.c_int), ("value", ct.c_uint64), ("mask", ct.c_uint64)]


def isolated() -> None:
    """Разрешает локальные UNIX-сокеты, запрещает остальные семейства и сетевые обращения."""
    lib = ct.CDLL("libseccomp.so.2")
    lib.seccomp_init.restype = ct.c_void_p
    ctx = ct.c_void_p(lib.seccomp_init(0x7FFF0000))
    if not ctx:
        sys.exit(1)
    for name in (b"socket", b"socketpair"):
        comparison = Compare(0, 1, 1, 0)
        if (
            lib.seccomp_rule_add_array(
                ctx,
                0x50000 | errno.EPERM,
                lib.seccomp_syscall_resolve_name(name),
                1,
                ct.byref(comparison),
            )
            != 0
        ):
            sys.exit(1)
    if lib.seccomp_load(ctx) != 0:
        sys.exit(1)
    os.execvp("soffice", ["soffice", *sys.argv[1:]])


def convert(data: bytes, ext: str, timeout: int) -> bytes:
    """Печатает копию в изолированном каталоге. При таймауте останавливает всю группу."""
    root = Path(".tmp/temp").resolve()
    root.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        base = Path(tmp)
        f = base / ("input." + ext)
        f.write_bytes(data)
        user = base / "profile/user"
        user.mkdir(parents=True)
        (user / "registrymodifications.xcu").write_text("""<?xml version="1.0"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting">
<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>2</value></prop></item>
</oor:items>""")
        args = [
            sys.executable,
            "-m",
            "app.infra.office",
            "--headless",
            "--nologo",
            "--norestore",
            "--nodefault",
            "--nolockcheck",
            "-env:UserInstallation=" + user.parent.as_uri(),
            "--convert-to",
            "pdf",
            "--outdir",
            tmp,
            str(f),
        ]
        with subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env={
                "PATH": os.environ["PATH"],
                "HOME": tmp,
                "TMPDIR": tmp,
                "LANG": "C.UTF-8",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        ) as proc:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                os.killpg(proc.pid, signal.SIGKILL)
                raise Problem("Истекло время печати документа") from exc
        dest = base / "input.pdf"
        require(not proc.returncode and dest.exists(), "LibreOffice не смог напечатать документ")
        return dest.read_bytes()


if __name__ == "__main__":
    isolated()
