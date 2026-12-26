import os
import pathlib
import typing

import tomlkit

import pyfltr.command.verification_evidence

_PARALLEL_OPTIONS: dict[str, tuple[str, ...]] = {
    "pytest": ("-n", "--numprocesses"),
    "pylint": ("-j", "--jobs"),
}
_AUTO_VALUES = frozenset({"auto", "logical", "0"})


def cpu_count() -> int:
    return os.cpu_count() or 1


def _interpret(raw: str) -> int | None:
    value = raw.strip()
    if value in _AUTO_VALUES:
        return cpu_count()
    try:
        parsed = int(value)
    except ValueError:
        return None
    return parsed if parsed >= 1 else None


def _scan_argv(argv: typing.Sequence[str], options: tuple[str, ...]) -> int | None:
    found: int | None = None
    for i, arg in enumerate(argv):
        for option in options:
            if arg == option:
                if i + 1 < len(argv):
                    interpreted = _interpret(argv[i + 1])
                    if interpreted is not None:
                        found = interpreted
            elif arg.startswith(f"{option}="):
                interpreted = _interpret(arg[len(option) + 1 :])
                if interpreted is not None:
                    found = interpreted
            elif option.startswith("-") and not option.startswith("--") and arg.startswith(option) and len(arg) > len(option):
                interpreted = _interpret(arg[len(option) :])
                if interpreted is not None:
                    found = interpreted
    return found


def _read_pyproject_workers(cwd: pathlib.Path, command: str, options: tuple[str, ...]) -> int | None:
    path = cwd / "pyproject.toml"
    try:
        if command == "pytest":
            return _scan_argv(pyfltr.command.verification_evidence.pytest_addopts(path) or [], options)
        document = tomlkit.parse(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, AttributeError):
        return None
    tool_table = document.get("tool")
    section = tool_table.get(command) if isinstance(tool_table, dict) else None
    if not isinstance(section, dict):
        return None
    # pylintは、直下と、`main`など全ての節の項目を順に読み、後の値を使う。 pyfltr: allow-comment
    entries = [
        entry for key, value in section.items() for entry in (value.items() if isinstance(value, dict) else ((key, value),))
    ]
    found: int | None = None
    for key, value in entries:
        if key in ("jobs", "j"):
            found = _interpret(str(value))
    return found


def estimate_tool_workers(command: str, values: dict[str, typing.Any], cwd: pathlib.Path) -> int:
    options = _PARALLEL_OPTIONS.get(command)
    if options is None:
        return 1
    argv: list[str] = []
    for key in (f"{command}-args", f"{command}-extend-args"):
        configured = values.get(key)
        if isinstance(configured, list):
            argv.extend(str(item) for item in configured)
    from_argv = _scan_argv(argv, options)
    if from_argv is not None:
        return from_argv
    from_config = _read_pyproject_workers(cwd, command, options)
    return from_config if from_config is not None else 1
