__lazy_modules__ = ["platformdirs", "yaml"]

import dataclasses
import datetime as dt
import hashlib
import json
import os
import pathlib
import shutil
import stat
import subprocess
import time
import typing

import platformdirs
import yaml

import pyfltr.command.process
import pyfltr.file_lock

PATCH_PATH = pathlib.Path(__file__).with_name("braces-3.0.3.patch")
PATCHED_DEPENDENCY = "braces@3.0.3"
MAIN_PACKAGE = "markdownlint-cli2"
INSTALL_DEFINITION = {"patchedDependencies": {PATCHED_DEPENDENCY: PATCH_PATH.name}, "packages": []}
CACHE_RETENTION_SECONDS = 7 * 24 * 60 * 60
CACHE_MAX_BYTES = 1024 * 1024 * 1024


@dataclasses.dataclass(frozen=True)
class MarkdownlintEnvironment:
    root: pathlib.Path
    settings: dict[str, typing.Any]
    cwd: pathlib.Path

    @property
    def executable(self) -> str:
        suffix = ".cmd" if os.name == "nt" else ""
        return str(self.root / "node_modules" / ".bin" / f"markdownlint-cli2{suffix}")


def _read_settings(cwd: pathlib.Path) -> dict[str, typing.Any]:
    result = subprocess.run(
        pyfltr.command.process.resolve_commandline(["pnpm", "config", "list", "--json"], dict(os.environ)),
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="backslashreplace",
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise ValueError(f"pnpmの設定取得に失敗しました: {result.stderr}。pnpmの設定を確認して再実行してください。")
    settings = json.loads(result.stdout)
    if not isinstance(settings, dict):
        raise ValueError("pnpmの設定出力がオブジェクトではありません。pnpmの導入状態を確認して再実行してください。")
    return settings


def resolve_environment(cwd: pathlib.Path) -> MarkdownlintEnvironment:
    try:
        settings = _read_settings(cwd)
        definition = json.dumps(
            {
                "install_in_place": True,
                "package": MAIN_PACKAGE,
                "settings": settings,
                "workspace": INSTALL_DEFINITION,
                "date": dt.datetime.now(dt.UTC).date().isoformat(),
            },
            sort_keys=True,
        ).encode()
        digest = hashlib.sha256(definition + PATCH_PATH.read_bytes()).hexdigest()
        cache = pathlib.Path(platformdirs.user_cache_dir("pyfltr", appauthor=False)) / "markdownlint"
        return MarkdownlintEnvironment(cache / digest, settings, cwd)
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise ValueError(
            f"markdownlintの取得環境を解決できません: {exc}。pnpmの導入と設定を確認して再実行してください。"
        ) from exc


def _setting_args(settings: dict[str, typing.Any], prefix: str = "") -> list[str]:
    result: list[str] = []
    for key, value in settings.items():
        name = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            result.extend(_setting_args(value, name))
        elif isinstance(value, list):
            result.extend(f"--config.{name}[]={item}" for item in value)
        elif value is not None:
            shown = str(value).lower() if isinstance(value, bool) else str(value)
            result.append(f"--config.{name}={shown}")
    return result


def _patch_is_recorded(root: pathlib.Path) -> bool:
    lock = root / "pnpm-lock.yaml"
    if not lock.is_file():
        return False
    metadata = yaml.safe_load(lock.read_text(encoding="utf-8"))
    return isinstance(metadata, dict) and PATCHED_DEPENDENCY in metadata.get("patchedDependencies", {})


def _cache_directories(root: pathlib.Path) -> typing.Iterator[pathlib.Path]:
    for candidate in root.parent.iterdir():
        digest_name = len(candidate.name) == 64 and all(char in "0123456789abcdef" for char in candidate.name)
        if (
            (candidate == root or digest_name or candidate.name.startswith("install-"))
            and not candidate.is_symlink()
            and candidate.is_dir()
        ):
            yield candidate


def _prune_environments(root: pathlib.Path) -> None:
    cutoff = time.time() - CACHE_RETENTION_SECONDS
    for candidate in _cache_directories(root):
        if candidate != root:
            try:
                if candidate.stat().st_mtime < cutoff:
                    shutil.rmtree(candidate)
            except FileNotFoundError:
                continue


def _check_cache_capacity(root: pathlib.Path) -> None:
    def raise_scan_error(error: OSError) -> typing.NoReturn:
        raise error

    total = 0
    for candidate in _cache_directories(root):
        for directory, subdirs, files in os.walk(candidate, onerror=raise_scan_error):
            # os.walkはジャンクションをたどり、過去の版が残したリンク切れで失敗する。 pyfltr: allow-comment
            subdirs[:] = [name for name in subdirs if not os.path.isjunction(os.path.join(directory, name))]
            for name in files:
                try:
                    metadata = (pathlib.Path(directory) / name).lstat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(metadata.st_mode):
                    total += metadata.st_size
                if total > CACHE_MAX_BYTES:
                    raise ValueError(
                        "markdownlintの取得環境が容量上限1 GiBを超えます。不要な取得環境を削除して再実行してください。"
                    )


def ensure_environment(environment: MarkdownlintEnvironment, *, timeout: float | None) -> None:
    root = environment.root
    try:
        lock = pyfltr.file_lock.FileLock(root.parent / ".install.lock")
        started = time.monotonic()
        while not lock.try_acquire():
            if timeout is not None and time.monotonic() - started >= timeout:
                raise ValueError("markdownlintの導入待ちがタイムアウトしました。")
            time.sleep(0.1)
        try:
            _ensure_locked(environment, timeout=timeout)
        finally:
            lock.release()
    except (OSError, ValueError, yaml.YAMLError) as exc:
        raise ValueError(
            f"markdownlintの修正済み環境を準備できません: {exc}。pnpmの設定と導入出力を確認して再実行してください。"
        ) from exc


def _ensure_locked(environment: MarkdownlintEnvironment, *, timeout: float | None) -> None:
    root = environment.root
    ready = root / ".ready"
    if ready.is_file() and pathlib.Path(environment.executable).is_file():
        if not _patch_is_recorded(root):
            raise ValueError(f"{root}のpnpm lockfileにパッチ適用記録がありません。この環境を削除して再実行してください。")
        root.touch()
        _prune_environments(root)
        return
    _prune_environments(root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir()
    try:
        shutil.copyfile(PATCH_PATH, root / PATCH_PATH.name)
        manifest = {
            "private": True,
            "dependencies": {MAIN_PACKAGE: "latest"},
            "pnpm": {"patchedDependencies": {PATCHED_DEPENDENCY: PATCH_PATH.name}},
        }
        (root / "package.json").write_text(json.dumps(manifest), encoding="utf-8")
        (root / "pnpm-workspace.yaml").write_text(json.dumps(INSTALL_DEFINITION), encoding="utf-8")
        commandline = [
            "pnpm",
            *_setting_args(environment.settings),
            "--dir",
            str(root),
            "install",
            "--config.frozen-lockfile=false",
            "--config.enableGlobalVirtualStore=false",
        ]
        proc = pyfltr.command.process.run_process_loop(commandline, dict(os.environ), cwd=environment.cwd, timeout=timeout)
        if proc.returncode != 0:
            raise ValueError(f"pnpmによるmarkdownlintの導入に失敗しました: {proc.stdout}")
        if not pathlib.Path(environment.executable).is_file():
            raise ValueError("pnpmの導入後にmarkdownlint-cli2の実行ファイルが見つかりません。")
        if not _patch_is_recorded(root):
            raise ValueError("pnpmがパッチを適用しませんでした。pnpmのpatchedDependencies設定を確認してください。")
        _check_cache_capacity(root)
        ready.touch()
    finally:
        if not ready.is_file():
            shutil.rmtree(root)
    _prune_environments(root)
