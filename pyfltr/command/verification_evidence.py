import configparser
import dataclasses
import os
import pathlib
import re
import shlex
import stat

import tomlkit
import tomlkit.exceptions


@dataclasses.dataclass(frozen=True)
class PytestOptions:
    known: bool
    basetemp: str | None = None
    workers: int | str | None = None
    maxfail: int | None = None


@dataclasses.dataclass(frozen=True)
class PytestExecution:
    cwd: str
    files: list[str]
    file_scope_confirmed: bool
    options: PytestOptions
    started_at: str
    finished_at: str
    returncode: int
    timed_out: bool


def pytest_options_from_text(text: str, *, cwd: pathlib.Path) -> PytestOptions:
    try:
        arguments = shlex.split(text)
    except ValueError:
        return PytestOptions(known=False)
    return pytest_options(arguments, cwd=cwd)


def _nonnegative_integer(value: str) -> int | None:
    if len(value) <= 10 and value.isascii() and value.isdecimal():
        return int(value)
    return None


def pytest_options(arguments: list[str], *, cwd: pathlib.Path, files: list[pathlib.Path] | None = None) -> PytestOptions:
    basetemp: str | None = None
    workers: int | str | None = None
    maxfail: int | None = None
    known = True
    remaining = iter(arguments)
    for argument in remaining:
        option, separator, value = argument.partition("=")
        if argument == "--tb=short" or _neutral_pytest_option(argument):
            continue
        if argument == "-p" and next(remaining, "") == "no:cacheprovider":
            continue
        if option == "--ignore":
            value = value if separator else next(remaining, "")
            if files is None or not _unrelated_pytest_path(cwd, value, files):
                known = False
            continue
        if option not in {"--basetemp", "--maxfail", "-n", "--numprocesses"}:
            known = False
            continue
        value = value if separator else next(remaining, "")
        if not value or value.startswith("-") or "\0" in value:
            known = False
        elif option == "--basetemp":
            known = known and basetemp is None
            basetemp = os.path.normpath(cwd / value)
        elif option == "--maxfail":
            parsed = _nonnegative_integer(value)
            known = known and parsed is not None and maxfail is None
            maxfail = parsed
        else:
            parsed_workers = value if value in {"auto", "logical"} else _nonnegative_integer(value)
            known = known and parsed_workers is not None and workers is None
            workers = parsed_workers
    return PytestOptions(known=known, basetemp=basetemp, workers=workers, maxfail=maxfail) if known else PytestOptions(False)


def _neutral_pytest_option(token: str) -> bool:
    if token in {"--showlocals", "-q", "-qq", "-v", "-vv"}:
        return True
    if re.fullmatch(r"-r[fEsxXwPpaAN]+", token):
        return True
    return bool(re.fullmatch(r"--(?:durations|durations-min|timeout)=[0-9]+(?:\.[0-9]+)?", token)) or token in {
        "--dist=worksteal",
        "--dist=load",
        "--dist=loadfile",
        "--dist=loadscope",
        "--dist=loadgroup",
        "--dist=no",
    }


def _unrelated_pytest_path(cwd: pathlib.Path, value: str, files: list[pathlib.Path]) -> bool:
    if not value or value.startswith("-") or "\0" in value:
        return False
    try:
        excluded = (cwd / value).resolve()
        return all(not file.resolve().is_relative_to(excluded) for file in files)
    except (OSError, RuntimeError):
        return False


_PYTEST_DEDICATED_CONFIGS = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini")
_PYTEST_CONFIGS = (*_PYTEST_DEDICATED_CONFIGS, "pyproject.toml", "tox.ini", "setup.cfg")


class _PytestIni(configparser.ConfigParser):
    def optionxform(self, optionstr: str) -> str:
        return optionstr


def _pytest_addopts(path: pathlib.Path) -> list[str] | None:
    if path.suffix == ".toml":
        document = tomlkit.parse(path.read_text(encoding="utf-8"))
        if path.name == "pyproject.toml":
            tool = document.unwrap().get("tool", {}).get("pytest")
            if not tool:
                return None
            table = tool.get("ini_options", tool)
        else:
            table = document.unwrap().get("pytest", {})
        value = table.get("addopts", [])
    else:
        config = _PytestIni(interpolation=None, default_section="")
        config.read_string(path.read_text(encoding="utf-8"))
        section = "tool:pytest" if path.name == "setup.cfg" else "pytest"
        if not config.has_section(section) and path.name not in _PYTEST_DEDICATED_CONFIGS:
            return None
        value = config.get(section, "addopts", fallback="")
    if isinstance(value, str):
        return shlex.split(value)
    if isinstance(value, list) and all(isinstance(arg, str) for arg in value):
        return value
    raise ValueError("pytest addopts")


def _project_addopts(cwd: pathlib.Path, files: list[pathlib.Path]) -> list[str] | None:
    # 空の専用設定も有効であり、他の設定を隠しうる。探索順やどの設定が優先されるかは推測しない。 pyfltr: allow-comment
    try:
        locations = {cwd, *(file.parent for file in files)}
        starts = locations | {location.resolve() for location in locations}
        directories = {parent for path in starts for parent in (path, *path.parents)}
        possible: list[list[str]] = []
        for directory in directories:
            for filename in _PYTEST_CONFIGS:
                path = directory / filename
                try:
                    if not stat.S_ISREG(path.stat().st_mode):
                        return None
                    options = _pytest_addopts(path)
                except FileNotFoundError:
                    continue
                if options is not None and options not in possible:
                    possible.append(options)
        if len(possible) > 1:
            return None
        return possible[0] if possible else []
    except (OSError, RuntimeError, ValueError, AttributeError, configparser.Error, tomlkit.exceptions.TOMLKitError):
        return None


def pytest_config_options(cwd: pathlib.Path, files: list[pathlib.Path]) -> PytestOptions:
    options = _project_addopts(cwd, files)
    return PytestOptions(False) if options is None else pytest_options(options, cwd=cwd, files=files)


def default_marker_filter(cwd: pathlib.Path, files: list[pathlib.Path]) -> str | None:
    addopts = _project_addopts(cwd, files)
    if addopts is None:
        return None
    markers = []
    remaining = []
    arguments = iter(addopts)
    for argument in arguments:
        if argument == "-m":
            markers.append(next(arguments, ""))
        elif argument.startswith("-m"):
            markers.append(argument[2:].removeprefix("="))
        else:
            remaining.append(argument)
    if len(markers) != 1 or not markers[0] or not pytest_options(remaining, cwd=cwd, files=files).known:
        return None
    return markers[0]


def merge_pytest_options(*sources: PytestOptions) -> PytestOptions:
    if not all(source.known for source in sources):
        return PytestOptions(False)
    return PytestOptions(
        known=True,
        basetemp=next((source.basetemp for source in reversed(sources) if source.basetemp is not None), None),
        workers=next((source.workers for source in reversed(sources) if source.workers is not None), None),
        maxfail=next((source.maxfail for source in reversed(sources) if source.maxfail is not None), None),
    )


def builtin_ty_settings(commandline: list[str], *, builtin: bool, cwd: pathlib.Path, root: pathlib.Path) -> dict[str, bool]:
    standard = builtin and commandline[:5] == ["uv", "run", "--frozen", "ty", "check"]
    return {"standard_invocation": standard, "options_known": standard and ty_options_known(commandline[5:], cwd, root)}


def ty_options_known(arguments: list[str], cwd: pathlib.Path, root: pathlib.Path) -> bool:
    remaining = iter(arguments)
    for option in remaining:
        if option == "--error-on-warning":
            continue
        if option not in {"--python-version", "--output-format", "--error", "--warn", "--ignore", "--extra-search-path"}:
            return False
        value = next(remaining, "")
        if not value or value.startswith("-") or "\0" in value:
            return False
        if option == "--extra-search-path":
            try:
                directory = (cwd / value).resolve()
                if not directory.is_relative_to(root.resolve()) or not directory.is_dir():
                    return False
            except (OSError, RuntimeError):
                return False
    return True
