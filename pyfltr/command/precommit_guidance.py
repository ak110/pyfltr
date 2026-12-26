# psutilとyamlは、`git commit`経由の起動の判定とpre-commit設定の読み取りで初めて使う時に読み込む。
# Python 3.15以上で遅延importとなり、それ未満のバージョンでは通常のimportとして扱われる（PEP 810）。
__lazy_modules__ = ["psutil", "yaml"]

import logging
import os
import pathlib
import typing

import psutil
import yaml

import pyfltr.config.config
import pyfltr.config.model

logger = logging.getLogger(__name__)


def is_running_under_precommit() -> bool:
    return os.environ.get("PRE_COMMIT") == "1"


_GIT_PROCESS_NAMES: frozenset[str] = frozenset({"git", "git.exe"})


def is_invoked_from_git_commit() -> bool:
    try:
        proc = psutil.Process(os.getppid())
        candidates = [proc, *proc.parents()]
    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
        return False
    for candidate in candidates:
        try:
            name = candidate.name()
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
        if name in _GIT_PROCESS_NAMES:
            return True
    return False


def detect_pyfltr_hooks(config_dir: pathlib.Path) -> list[str]:
    config_path = config_dir / ".pre-commit-config.yaml"
    if not config_path.exists():
        return []

    # 読めない設定の誤りは、この後に起動するprek・pre-commitが報告する。 pyfltr: allow-comment
    try:
        data = yaml.safe_load(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return []

    if not isinstance(data, dict):
        return []

    hook_ids: list[str] = []
    for repo in _as_list(data.get("repos")):
        if not isinstance(repo, dict):
            continue
        for hook in _as_list(repo.get("hooks")):
            if not isinstance(hook, dict):
                continue
            entry = hook.get("entry", "")
            if isinstance(entry, str) and "pyfltr" in entry:
                hook_id = hook.get("id", "")
                if isinstance(hook_id, str) and hook_id:
                    hook_ids.append(hook_id)
    return hook_ids


def _as_list(value: typing.Any) -> list[typing.Any]:
    return value if isinstance(value, list) else []


def build_skip_value(
    config: pyfltr.config.model.Config,
    config_dir: pathlib.Path,
    command: typing.Literal["pre-commit", "prek"],
) -> str:
    skip_ids: list[str] = list(pyfltr.config.model.required_command_setting(config.values, command, "skip"))
    if pyfltr.config.model.required_command_setting(config.values, command, "auto-skip"):
        auto_ids = detect_pyfltr_hooks(config_dir)
        for hook_id in auto_ids:
            if hook_id not in skip_ids:
                skip_ids.append(hook_id)
    if skip_ids:
        logger.debug("%s SKIP対象: %s", command, ", ".join(skip_ids))
    return ",".join(skip_ids)
