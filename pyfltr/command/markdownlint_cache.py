__lazy_modules__ = ["platformdirs"]

import collections.abc
import os
import pathlib
import shutil
import time

import platformdirs

import pyfltr.file_lock

CACHE_RETENTION_SECONDS = 7 * 24 * 60 * 60
CACHE_DIR_ENV = "_PYFLTR_MARKDOWNLINT_CACHE_DIR"
_HEX_CHARS = frozenset("0123456789abcdef")


def default_cache_dir() -> pathlib.Path:
    override = os.environ.get(CACHE_DIR_ENV)
    if override:
        return pathlib.Path(override)
    return pathlib.Path(platformdirs.user_cache_dir("pyfltr", appauthor=False)) / "markdownlint"


def _is_link(path: pathlib.Path) -> bool:
    return path.is_symlink() or os.path.isjunction(path)


def _legacy_environment_directories(cache_dir: pathlib.Path) -> collections.abc.Iterator[pathlib.Path]:
    for candidate in cache_dir.iterdir():
        name = candidate.name
        is_digest_dir = len(name) == 64 and all(char in _HEX_CHARS for char in name)
        if (is_digest_dir or name.startswith("install-")) and not _is_link(candidate) and candidate.is_dir():
            yield candidate


def prune_legacy_environments(cache_dir: pathlib.Path | None = None) -> None:
    target_dir = default_cache_dir() if cache_dir is None else cache_dir
    try:
        if _is_link(target_dir) or not target_dir.is_dir():
            return
        lock = pyfltr.file_lock.FileLock(target_dir / ".install.lock")
        if not lock.try_acquire():
            return
        try:
            cutoff = time.time() - CACHE_RETENTION_SECONDS
            for candidate in _legacy_environment_directories(target_dir):
                try:
                    if candidate.stat().st_mtime < cutoff:
                        shutil.rmtree(candidate)
                except OSError:
                    continue
        finally:
            lock.release()
    except OSError:
        return
