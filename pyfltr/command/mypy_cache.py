import collections.abc
import configparser
import contextlib
import dataclasses
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import typing

import tomlkit
import tomlkit.exceptions

import pyfltr.command.core_
import pyfltr.command.process
import pyfltr.executable
import pyfltr.file_lock
import pyfltr.timestamps
import pyfltr.user_cache
import pyfltr.warnings_

CACHE_DIR_ENV = "MYPY_CACHE_DIR"
_CONFIG_NAMES = ("mypy.ini", ".mypy.ini")
_SHARED_CONFIG_NAMES = ("pyproject.toml", "setup.cfg")
_REPOSITORY_ROOT_MARKERS = (".git", ".hg")
_POLL_INTERVAL = 0.2
_METADATA = ".pyfltr-worktree.json"
_LOCK_DIR = ".pyfltr-lock"
_DISTRIBUTIONS = (
    "import importlib.metadata as m, json; "
    "print(json.dumps(sorted((d.metadata['Name'], d.version) for d in m.distributions())))"
)
_GIT_ENV_OVERRIDES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR")

_local_locks_guard = threading.Lock()
_local_locks: dict[str, threading.Lock] = {}


def apply(
    params: pyfltr.command.core_.ExecutionParams, env: collections.abc.Mapping[str, str], *, cwd: pathlib.Path
) -> pyfltr.command.core_.ExecutionParams:
    """mypyの実効のキャッシュ保存先を決め、明示が無ければ`--cache-dir`を加える。 pyfltr: allow-comment

    明示の優先順位とパスの展開はmypy 2.4.1の`process_options`に合わせる。
    返す`cache_lock_target`は排他の対象で、キャッシュを書かない指定（`os.devnull`）では`None`とする。
    """
    prefix_len = len(params.commandline_prefix)
    arguments = params.commandline[prefix_len:]
    value = _explicit_cache_dir(arguments, env, cwd=cwd)
    commandline = params.commandline
    worktree = None
    if value is None:
        default, worktree = _default_cache(cwd)
        value = str(default)
        commandline = [*commandline[:prefix_len], f"--cache-dir={value}", *commandline[prefix_len:]]
    target = None if value == os.devnull else (cwd / value).resolve()
    return dataclasses.replace(params, commandline=commandline, cache_lock_target=target, cache_seed_worktree=worktree)


def default_cache_dir(cwd: pathlib.Path) -> pathlib.Path:
    """明示の無いmypyに渡す保存先。Git内ではworktreeごとに分かれる。 pyfltr: allow-comment"""
    return _default_cache(cwd)[0]


def _default_cache(cwd: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path | None]:
    base = pyfltr.user_cache.default_cache_root() / "mypy"
    repository = _repository_key(cwd)
    if repository is None:
        return base / _digest(os.path.normcase(str(cwd.resolve()))), None
    key, worktree = repository
    return base / _digest(key) / _digest(os.path.normcase(str(worktree))), worktree


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def _repository_key(cwd: pathlib.Path) -> tuple[str, pathlib.Path] | None:
    env = {name: value for name, value in os.environ.items() if name not in _GIT_ENV_OVERRIDES}
    try:
        result = subprocess.run(
            pyfltr.executable.launch_arguments(
                ["git", "rev-parse", "--path-format=absolute", "--git-common-dir", "--show-toplevel", "--show-prefix"]
            ),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
            check=False,
            cwd=str(cwd),
            env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not isinstance(result.stdout, str):
        return None
    lines = result.stdout.splitlines()
    if len(lines) < 2 or not lines[0] or not lines[1]:
        return None
    common_dir = pathlib.Path(lines[0]).resolve()
    worktree = pathlib.Path(lines[1]).resolve()
    prefix = lines[2] if len(lines) > 2 else ""
    return f"{os.path.normcase(str(common_dir))}\n{prefix}", worktree


@dataclasses.dataclass(frozen=True)
class CacheMetadata:
    worktree: str
    fingerprint: str | None


def run_with_default_cache(
    request: pyfltr.command.core_.ExecutionRequest,
    target: pathlib.Path,
    worktree: pathlib.Path,
) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
    fingerprint = _dependency_fingerprint(request)
    path = target / _METADATA
    try:
        _seed_and_clean(target, fingerprint)
    except OSError as error:
        _warn_seed_failure(target, error)
    try:
        target.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        _write_metadata(path, CacheMetadata(str(worktree), None))
    except OSError as error:
        _warn_seed_failure(target, error)

    result = pyfltr.command.process.run_process(request)
    if (
        fingerprint is not None
        and not result.timeout_exceeded
        and result.returncode in (0, 1)
        and "error: INTERNAL ERROR" not in result.stdout
    ):
        try:
            _write_metadata(path, CacheMetadata(str(worktree), fingerprint))
        except OSError as error:
            _warn_seed_failure(target, error)
    return result


def _dependency_fingerprint(request: pyfltr.command.core_.ExecutionRequest) -> str | None:
    prefix = request.params.commandline_prefix
    args = request.params.commandline[len(prefix) :]
    cwd = request.cwd or request.ctx.base.start_cwd
    config_file = _scan_arguments(args)[1]
    found = _find_config(cwd, request.env) if config_file is None else _read_config(cwd / config_file)
    settings = (found[1] or {}) if found is not None else {}
    if (
        any(arg.partition("=")[0] in {"--no-site-packages", "--python-executable", "--python-version"} for arg in args)
        or bool(settings.get("no_site_packages"))
        or settings.get("python_executable") is not None
        or settings.get("python_version") is not None
    ):
        return None
    if prefix == ["uv", "run", "--frozen", "mypy"]:
        probe = [*prefix[:-1], "python"]
    elif (
        len(prefix) == 1
        and pathlib.Path(prefix[0]).is_absolute()
        and (pathlib.Path(prefix[0]).parent == pathlib.Path(sys.executable).parent and pathlib.Path(prefix[0]).stem == "mypy")
    ):
        probe = [sys.executable]
    else:
        return None
    try:
        observed = subprocess.run(
            pyfltr.executable.launch_arguments([*probe, "-c", _DISTRIBUTIONS], request.env),
            capture_output=True,
            encoding="utf-8",
            timeout=15,
            check=False,
            cwd=cwd,
            env=request.env,
        )
        if observed.returncode == 0 and observed.stdout.strip():
            return _digest(observed.stdout.strip())
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        pass
    return None


def _read_metadata(candidate: pathlib.Path) -> CacheMetadata | None:
    try:
        values: typing.Any = json.loads((candidate / _METADATA).read_text(encoding="utf-8"))
        worktree = values["worktree"]
        fingerprint = values["fingerprint"]
        if (
            isinstance(worktree, str)
            and pathlib.Path(worktree).is_absolute()
            and _digest(os.path.normcase(worktree)) == candidate.name
            and (fingerprint is None or isinstance(fingerprint, str))
        ):
            return CacheMetadata(worktree, fingerprint)
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return None


def _write_metadata(path: pathlib.Path, meta: CacheMetadata) -> None:
    payload = json.dumps(dataclasses.asdict(meta), ensure_ascii=False)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temp = pathlib.Path(directory) / _METADATA
        temp.write_text(payload, encoding="utf-8")
        temp.replace(path)


def _seed_and_clean(target: pathlib.Path, fingerprint: str | None) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    entries: list[tuple[int, pathlib.Path]] = []
    for candidate in target.parent.iterdir():
        if candidate == target or candidate.is_symlink() or not candidate.is_dir():
            continue
        try:
            timestamp = (candidate / _METADATA).stat().st_mtime_ns
        except FileNotFoundError:
            continue
        entries.append((timestamp, candidate))
    for _, candidate in sorted(entries, reverse=True):
        with _try_hold(candidate) as acquired:
            if not acquired or candidate.is_symlink():
                continue
            meta = _read_metadata(candidate)
            if meta is None:
                continue
            try:
                pathlib.Path(meta.worktree).stat()
            except FileNotFoundError:
                for child in candidate.iterdir():
                    if child.name == _LOCK_DIR:
                        continue
                    if child.is_dir() and not child.is_symlink():
                        shutil.rmtree(child)
                    else:
                        child.unlink()
                continue
            if (
                fingerprint is not None
                and meta.fingerprint == fingerprint
                and not any(child.name != _LOCK_DIR for child in target.iterdir())
            ):
                with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
                    copied = pathlib.Path(tmp) / "cache"
                    shutil.copytree(candidate, copied, symlinks=True, ignore=shutil.ignore_patterns(_LOCK_DIR))
                    for child in copied.iterdir():
                        child.rename(target / child.name)


def _warn_seed_failure(target: pathlib.Path, error: OSError) -> None:
    pyfltr.warnings_.emit_warning(
        source="mypy-cache-seed",
        message=f"mypyのキャッシュ（{target}）を準備できませんでした: {error}。複写せずにmypyを実行します。",
        hint="繰り返し発生する場合は、キャッシュ保存先の空き容量と書き込み権限を確認してください。",
    )


def _explicit_cache_dir(arguments: list[str], env: collections.abc.Mapping[str, str], *, cwd: pathlib.Path) -> str | None:
    cli_value, config_file = _scan_arguments(arguments)
    value = _config_cache_dir(config_file, env, cwd=cwd)
    env_value = env.get(CACHE_DIR_ENV, "")
    if env_value.strip():
        value = env_value
    if value is not None:
        value = os.path.expanduser(value)
    if cli_value is not None:
        value = cli_value
    return value


def _scan_arguments(arguments: list[str]) -> tuple[str | None, str | None]:
    values: dict[str, str | None] = {"--cache-dir": None, "--config-file": None}
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--":
            break
        name, separator, value = argument.partition("=")
        if name in values:
            if separator:
                values[name] = value
            elif index + 1 < len(arguments):
                index += 1
                values[name] = arguments[index]
        index += 1
    return values["--cache-dir"], values["--config-file"]


def _config_cache_dir(config_file: str | None, env: collections.abc.Mapping[str, str], *, cwd: pathlib.Path) -> str | None:
    if config_file is not None:
        if not config_file:
            return None
        found = _read_config(cwd / config_file)
    else:
        found = _find_config(cwd, env)
    if found is None:
        return None
    path, section = found
    value = section.get("cache_dir") if section is not None else None
    if not isinstance(value, str):
        return None
    variables = {**env, "MYPY_CONFIG_FILE_DIR": str(path.parent.absolute())}
    return _expand_variables(os.path.expanduser(value), variables)


def _find_config(
    cwd: pathlib.Path, env: collections.abc.Mapping[str, str]
) -> tuple[pathlib.Path, collections.abc.Mapping[str, typing.Any] | None] | None:
    current = cwd.absolute()
    while True:
        for name in (*_CONFIG_NAMES, *_SHARED_CONFIG_NAMES):
            found = _read_config(current / name)
            if found is not None:
                return found
        if any((current / marker).exists() for marker in _REPOSITORY_ROOT_MARKERS) or current.parent == current:
            break
        current = current.parent
    for name in _user_config_files(env):
        found = _read_config(pathlib.Path(name))
        if found is not None:
            return found
    return None


def _user_config_files(env: collections.abc.Mapping[str, str]) -> list[str]:
    names = ["~/.config/mypy/config", "~/.mypy.ini"]
    if env.get("XDG_CONFIG_HOME"):
        names.insert(0, os.path.join(env["XDG_CONFIG_HOME"], "mypy/config"))
    return [os.path.expanduser(name) for name in names]


def _read_config(path: pathlib.Path) -> tuple[pathlib.Path, collections.abc.Mapping[str, typing.Any] | None] | None:
    """mypyの`_parse_individual_file`と同じく、採用されない設定ファイルでは`None`を返す。 pyfltr: allow-comment"""
    if not path.exists():
        return None
    try:
        if path.suffix == ".toml":
            document = tomlkit.parse(path.read_text(encoding="utf-8"))
            tool = document.get("tool", {})
            section = tool.get("mypy") if isinstance(tool, collections.abc.Mapping) else None
            if not isinstance(section, collections.abc.Mapping):
                return None
            return path, section
        parser = configparser.RawConfigParser()
        parser.read(path, encoding="utf-8")
    except (OSError, ValueError, configparser.Error, tomlkit.exceptions.TOMLKitError):
        return None
    if not parser.has_section("mypy"):
        return None if path.name in _SHARED_CONFIG_NAMES else (path, None)
    return path, parser["mypy"]


def _expand_variables(value: str, variables: collections.abc.Mapping[str, str]) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group("braced") or match.group("plain") or match.group("percent")
        return variables.get(name, match.group(0))

    pattern = r"\$\{(?P<braced>[^}]+)\}|\$(?P<plain>\w+)"
    if sys.platform == "win32":
        pattern += r"|%(?P<percent>[^%]+)%"
    return re.sub(pattern, replace, value)


def _lock_key(target: pathlib.Path) -> str:
    return _digest(os.path.normcase(str(target)))


def cache_lock_path(target: pathlib.Path) -> pathlib.Path:
    return target / _LOCK_DIR / "mypy.lock"


def _thread_lock(key: str) -> threading.Lock:
    with _local_locks_guard:
        return _local_locks.setdefault(key, threading.Lock())


@contextlib.contextmanager
def _try_hold(target: pathlib.Path) -> collections.abc.Generator[bool, None, None]:
    key = _lock_key(target)
    local = _thread_lock(key)
    if not local.acquire(blocking=False):
        yield False
        return
    try:
        lock = pyfltr.file_lock.FileLock(cache_lock_path(target))
        acquired = lock.try_acquire()
        try:
            yield acquired
        finally:
            if acquired:
                lock.release()
    finally:
        local.release()


@contextlib.contextmanager
def hold(
    target: pathlib.Path,
    *,
    cwd: pathlib.Path | None = None,
    should_abort: collections.abc.Callable[[], bool] | None = None,
) -> collections.abc.Generator[None, None, None]:
    """同じ保存先を使うmypyの実行を、同じOSアカウントのプロセスとスレッドの間で1件ずつにする。 pyfltr: allow-comment

    待機を`should_abort`で取り消した場合と、待機中に`terminate_active_processes`で実行中の処理の停止を求められた場合は、
    `InterruptedExecution`を送出する。
    """
    terminations = pyfltr.command.process.termination_count()

    def aborted() -> bool:
        return pyfltr.command.process.termination_count() != terminations or (should_abort is not None and should_abort())

    key = _lock_key(target)
    local = _thread_lock(key)
    while not local.acquire(timeout=_POLL_INTERVAL):
        if aborted():
            raise pyfltr.command.process.InterruptedExecution
    try:
        with _hold_file_lock(target, cwd=cwd, should_abort=aborted):
            if aborted():
                raise pyfltr.command.process.InterruptedExecution
            yield
    finally:
        local.release()


@contextlib.contextmanager
def _hold_file_lock(
    target: pathlib.Path,
    *,
    cwd: pathlib.Path | None,
    should_abort: collections.abc.Callable[[], bool],
) -> collections.abc.Generator[None, None, None]:
    lock = pyfltr.file_lock.FileLock(cache_lock_path(target))
    owner_path = lock.path.with_suffix(".owner.json")
    notified = False
    while not lock.try_acquire():
        if should_abort():
            raise pyfltr.command.process.InterruptedExecution
        if not notified:
            notified = True
            _notify_wait(target, owner_path)
        time.sleep(_POLL_INTERVAL)
    try:
        with contextlib.suppress(OSError):
            owner_path.write_text(
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "cwd": str(cwd) if cwd is not None else os.getcwd(),
                        "acquired_at": pyfltr.timestamps.now_iso(),
                        "cache_dir": str(target),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        yield
    finally:
        with contextlib.suppress(OSError):
            owner_path.write_text("", encoding="utf-8")
        lock.release()


def _notify_wait(target: pathlib.Path, owner_path: pathlib.Path) -> None:
    pyfltr.warnings_.emit_warning(
        source="mypy-cache-lock",
        message=(
            f"同じmypyのキャッシュ保存先（{target}）を別のプロセスのmypyが使用中のため（{_describe_owner(owner_path)}）、"
            "その終了を待ってからmypyを実行します。待機時間はmypyのタイムアウトに含めません。"
        ),
        hint=(
            "対応不要です。待機をやめる場合は実行を中断してください（端末ではCtrl+C、MCPでは要求の取り消し）。"
            "待たずに実行するには、mypyの設定の`cache_dir`か環境変数`MYPY_CACHE_DIR`で別の保存先を指定してください。"
        ),
    )


def _describe_owner(owner_path: pathlib.Path) -> str:
    try:
        raw: typing.Any = json.loads(owner_path.read_text(encoding="utf-8"))
        acquired_at = pyfltr.timestamps.local_iso(str(raw["acquired_at"]))
        return f"保持者: pid={int(raw['pid'])}、cwd={raw['cwd']}、取得={acquired_at}"
    except (OSError, ValueError, TypeError, KeyError):
        return "保持者の記録を読めません"
