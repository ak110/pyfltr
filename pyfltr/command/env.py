import os
import pathlib
import shutil
import stat
import typing

import pyfltr.config.model

logger = __import__("logging").getLogger(__name__)


def get_env_path(env: dict[str, str]) -> str | None:
    if os.name == "nt":
        for key, value in env.items():
            if key.upper() == "PATH":
                return value
        return None
    return env.get("PATH")


_MISE_TOOL_PATH_MARKERS: tuple[str, ...] = (
    "/mise/installs/",
    "/mise/dotnet-root",
    "/mise/shims",
)


def _normalize_path_entry_for_dedup(entry: str) -> str:
    if os.name == "nt":
        return entry.replace("/", "\\").rstrip("\\").lower()
    return entry.rstrip("/")


def _detect_path_key(env: "typing.Mapping[str, str]") -> str | None:
    if os.name == "nt":
        for key in env:
            if key.upper() == "PATH":
                return key
        return None
    return "PATH" if "PATH" in env else None


def _dedupe_path_value(path_value: str) -> str:
    sep = os.pathsep
    seen: set[str] = set()
    result: list[str] = []
    for entry in path_value.split(sep):
        key = _normalize_path_entry_for_dedup(entry)
        if key in seen:
            continue
        seen.add(key)
        result.append(entry)
    return sep.join(result)


def dedupe_environ_path(environ: "typing.MutableMapping[str, str]") -> bool:
    key = _detect_path_key(environ)
    if key is None:
        return False
    original = environ[key]
    deduped = _dedupe_path_value(original)
    if original == deduped:
        return False
    environ[key] = deduped
    return True


def _is_mise_tool_path(entry: str) -> bool:
    if entry == "":
        return False
    normalized = entry.replace("\\", "/")
    if os.name == "nt":
        normalized = normalized.lower()
    return any(marker in normalized for marker in _MISE_TOOL_PATH_MARKERS)


def _strip_mise_tool_paths(path_value: str) -> str:
    sep = os.pathsep
    return sep.join(entry for entry in path_value.split(sep) if not _is_mise_tool_path(entry))


def build_mise_subprocess_env(env: dict[str, str]) -> dict[str, str]:
    new_env = env.copy()
    key = _detect_path_key(new_env)
    if key is None:
        return new_env
    new_env[key] = _strip_mise_tool_paths(new_env[key])
    return new_env


_PNPM_AGE = "NPM_CONFIG_MINIMUM_RELEASE_AGE"


def _npmrc_needs_age(path: pathlib.Path) -> bool:
    try:
        if not stat.S_ISREG(path.stat().st_mode):
            return True
        with path.open(encoding="utf-8-sig") as stream:
            for raw in stream:
                line = raw.strip()
                if line.startswith(("#", ";")):
                    continue
                key, _, value = line.partition("=")
                if key.strip().strip("\"'").lower() in {"userconfig", "globalconfig", "prefix"}:
                    return True
                if "${" in key or "\\" in key:
                    return True
                if not value.lstrip().startswith(('"', "'")) and "\\" not in value:
                    value = value.partition("#")[0].partition(";")[0]
                if _PNPM_AGE in value.upper() or "\\u" in value:
                    return True
            return False
    except FileNotFoundError:
        return False
    except (OSError, UnicodeError):
        return True


def _needs_pnpm_age(commandline: typing.Sequence[str], cwd: pathlib.Path | None, env: dict[str, str]) -> bool:
    if not commandline or cwd is None or not cwd.is_absolute():
        return True
    executable = pathlib.Path(commandline[0]).stem.lower()
    if executable == "uv" and len(commandline) >= 4 and list(commandline[1:3]) == ["run", "--frozen"]:
        executable = pathlib.Path(commandline[3]).stem.lower()
    if executable not in {"npm", "npx"}:
        return True

    if any(arg.lower().startswith(("--userc", "--globalc", "--pref")) for arg in commandline):
        return True
    node = shutil.which("node", path=get_env_path(env))
    if not node:
        return True
    try:
        prefix = pathlib.Path(node).resolve().parent
        if os.name != "nt":
            prefix = prefix.parent
        project = cwd.resolve()
        paths = [directory / ".npmrc" for directory in (project, *project.parents)]
        paths.extend(
            (
                pathlib.Path.home() / ".npmrc",
                prefix / "etc/npmrc",
                prefix / "lib/node_modules/npm/npmrc",
                prefix / "node_modules/npm/npmrc",
            )
        )
        if os.name == "nt" and "APPDATA" in env:
            paths.append(pathlib.Path(env["APPDATA"]) / "npm/etc/npmrc")
        for key, value in env.items():
            if key.upper() in {"NPM_CONFIG_PREFIX", "PREFIX", "DESTDIR"}:
                return True
            if key.upper() in {"NPM_CONFIG_USERCONFIG", "NPM_CONFIG_GLOBALCONFIG"}:
                if "$" in value or "~" in value:
                    return True
                paths.append(cwd / value)
        return any(_npmrc_needs_age(path) for path in paths)
    except (OSError, RuntimeError):
        return True


def build_subprocess_env(
    config: "typing.Any",
    command: str,
    *,
    commandline: typing.Sequence[str] = (),
    cwd: pathlib.Path | None = None,
    via_mise: bool = False,
    effective_runner: str | None = None,
) -> dict[str, str]:
    env = os.environ.copy()
    if via_mise:
        env = build_mise_subprocess_env(env)
    if effective_runner == "uv":
        env.pop("VIRTUAL_ENV", None)
    # サプライチェーン攻撃対策: パッケージ取得系ツールの最小待機期間を既定で設定する。
    # pnpmはnpm互換のconfig環境変数方式 （NPM_CONFIG_<SNAKE_CASE>） を採用する。
    env.setdefault("UV_EXCLUDE_NEWER", "1 day")
    if _PNPM_AGE not in env and _needs_pnpm_age(commandline, cwd, env):
        env[_PNPM_AGE] = "1440"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Windowsのcp932/cp1252などに依存せず、ツール側のopen()/Path.read_text() をUTF-8で動かす。
    # 例: uv-sortがpyproject.tomlをエンコーディング未指定で読み込む箇所で発生する
    # UnicodeDecodeErrorを回避する。
    env["PYTHONUTF8"] = "1"
    if pyfltr.config.model.command_setting(config.values, command, "devmode", False):
        env["PYTHONDEVMODE"] = "1"
    env["COLUMNS"] = str(min(max(shutil.get_terminal_size().columns - 4, 80), 128))
    return env
