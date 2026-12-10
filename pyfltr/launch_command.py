# シェルの祖先を判定するのはモジュール起動の案内を組み立てる時だけ。 pyfltr: allow-comment
__lazy_modules__ = ["psutil"]

import contextlib
import functools
import pathlib
import shlex
import subprocess
import sys

import psutil


@functools.lru_cache(maxsize=1)
def _launcher_shell() -> str:
    with contextlib.suppress(psutil.Error):
        for process in psutil.Process().parents():
            name = pathlib.Path(process.name()).stem.casefold()
            if name in {"pwsh", "powershell"}:
                return "powershell"
            if name == "cmd":
                return "cmd"
            if name in {"bash", "sh", "dash", "zsh", "fish", "ksh", "ash"}:
                return "posix"
    return "powershell" if sys.platform == "win32" else "posix"


def format_command(parts: list[str]) -> str:
    if parts[1:3] != ["-m", "pyfltr"]:
        return shlex.join(parts)
    shell = _launcher_shell()
    if shell == "powershell":

        def quote(part: str) -> str:
            return part if shlex.quote(part) == part else "'" + part.replace("'", "''") + "'"

        command = " ".join(map(quote, parts))
        return command if quote(parts[0]) == parts[0] else "& " + command
    if shell == "cmd":
        return f'"{parts[0]}" {subprocess.list2cmdline(parts[1:])}'
    return shlex.join(parts)
