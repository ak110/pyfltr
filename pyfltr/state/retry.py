import logging
import os
import pathlib
import sys

import pyfltr.command.core_
import pyfltr.launch_command
import pyfltr.paths

logger = logging.getLogger(__name__)

_VALUE_OPTIONS: frozenset[str] = frozenset(
    {
        "--commands",
        "--from-run",
        "--output-format",
        "--output-file",
        "--work-dir",
        "-j",
        "--jobs",
    }
)


_UVX_PREFIX: tuple[str, ...] = ("uvx", "--from", "pyfltr2", "pyfltr")
"""uvx経由の起動前置き。 pyfltr: allow-comment

配布名（pyfltr2）と実行ファイル名が異なり、`uvx pyfltr`では旧配布物を取得するため`--from`を付ける。
"""


def _runs_in_uvx_environment() -> bool:
    # uvxは環境変数`UV`を設定し、uvのキャッシュの`archive-v0`配下の一時環境で起動する。 pyfltr: allow-comment
    # `uv tool install`で導入済みなら、受領記録`uv-receipt.toml`を持つツール環境を再利用する。 pyfltr: allow-comment
    # 追加依存付きの`uv run`は`builds-v0`を使う。/procの無いWindowsでも判定できる。 pyfltr: allow-comment
    if not os.environ.get("UV"):
        return False
    prefix = pathlib.Path(sys.prefix)
    return prefix.parent.name == "archive-v0" or (prefix / "uv-receipt.toml").is_file()


def detect_launcher_prefix() -> list[str]:
    main_spec = getattr(sys.modules.get("__main__"), "__spec__", None)
    if main_spec is not None and main_spec.name == "pyfltr.__main__":
        return [sys.executable, "-m", "pyfltr"]
    fallback = list(_UVX_PREFIX) if _runs_in_uvx_environment() else [os.path.basename(sys.argv[0]) or "pyfltr"]
    try:
        with open("/proc/self/status", encoding="utf-8") as f:
            ppid_line = next((line for line in f if line.startswith("PPid:")), None)
        if ppid_line is None:
            return fallback
        ppid = ppid_line.split(":", 1)[1].strip()
        with open(f"/proc/{ppid}/cmdline", "rb") as f:
            raw = f.read()
    except OSError:
        return fallback
    tokens = [tok.decode("utf-8", errors="replace") for tok in raw.split(b"\0") if tok]
    if not tokens:
        return fallback
    launcher = os.path.basename(tokens[0])
    if launcher == "uv" and len(tokens) >= 2 and tokens[1] == "run":
        return ["uv", "run", "pyfltr"]
    # `uvx`は`uv tool uvx`として自身を起動し直すため、親のargvは`uv tool uvx ...`になる。 pyfltr: allow-comment
    if launcher == "uvx" or (launcher == "uv" and tokens[1:3] in (["tool", "uvx"], ["tool", "run"])):
        return list(_UVX_PREFIX)
    return fallback


def build_retry_args_template(sys_args: list[str]) -> list[str]:
    result: list[str] = []
    i = 0
    while i < len(sys_args):
        arg = sys_args[i]
        if arg == "--commands":
            result.extend([arg, ""])
            i += 2
            continue
        if arg.startswith("--commands="):
            result.append("--commands=")
            i += 1
            continue
        if arg == "--only-failed":
            i += 1
            continue
        if arg == "--from-run":
            i += 2
            continue
        if arg.startswith("--from-run="):
            i += 1
            continue
        result.append(arg)
        i += 1
    return result


def build_retry_command(
    args_template: list[str],
    launcher_prefix: list[str],
    *,
    tool: str,
    target_files: list[pathlib.Path],
    target_base_cwd: str,
) -> str:
    cwd_path = pathlib.Path(target_base_cwd)
    filtered: list[str] = []
    seen_subcommand = False
    i = 0
    while i < len(args_template):
        arg = args_template[i]
        if arg.startswith("-"):
            filtered.append(arg)
            if "=" not in arg and i + 1 < len(args_template):
                next_arg = args_template[i + 1]
                if not next_arg.startswith("-") and _option_takes_value(arg):
                    filtered.append(next_arg)
                    i += 2
                    continue
            i += 1
            continue
        if not seen_subcommand:
            filtered.append(arg)
            seen_subcommand = True
            i += 1
            continue
        i += 1

    replaced: list[str] = []
    j = 0
    commands_replaced = False
    while j < len(filtered):
        arg = filtered[j]
        if arg == "--commands":
            replaced.extend(["--commands", tool])
            commands_replaced = True
            j += 2 if j + 1 < len(filtered) else 1
            continue
        if arg == "--commands=":
            replaced.append(f"--commands={tool}")
            commands_replaced = True
            j += 1
            continue
        if arg.startswith("--commands="):
            replaced.append(f"--commands={tool}")
            commands_replaced = True
            j += 1
            continue
        replaced.append(arg)
        j += 1
    if not commands_replaced:
        insert_at = 0
        for k, tok in enumerate(replaced):
            if not tok.startswith("-"):
                insert_at = k + 1
                break
        replaced[insert_at:insert_at] = ["--commands", tool]

    target_strs: list[str] = []
    for target in target_files:
        if target.is_absolute():
            target_strs.append(str(target))
        else:
            target_strs.append(str((cwd_path / target).resolve(strict=False)))

    parts: list[str] = [*launcher_prefix, *replaced, *target_strs]
    return pyfltr.launch_command.format_command(parts)


def populate_retry_command(
    result: pyfltr.command.core_.CommandResult,
    *,
    retry_args_template: list[str],
    launcher_prefix: list[str],
    target_base_cwd: str,
) -> None:
    if result.cached:
        return
    if not result.needs_rerun:
        return
    filtered_targets = filter_failed_files(result, start_cwd=pathlib.Path(target_base_cwd))
    result.retry_command = build_retry_command(
        retry_args_template,
        launcher_prefix,
        tool=result.command,
        target_files=filtered_targets,
        target_base_cwd=target_base_cwd,
    )


def filter_failed_files(result: pyfltr.command.core_.CommandResult, *, start_cwd: pathlib.Path) -> list[pathlib.Path]:
    if not result.errors:
        return []
    failed_keys = {pyfltr.paths.to_match_key(error.file, start_cwd=start_cwd) for error in result.errors if error.file}
    if not failed_keys:
        return []
    return [target for target in result.target_files if pyfltr.paths.to_match_key(target, start_cwd=start_cwd) in failed_keys]


def _option_takes_value(opt: str) -> bool:
    if opt.endswith("-args"):
        return True
    return opt in _VALUE_OPTIONS
