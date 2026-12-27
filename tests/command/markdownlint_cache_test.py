import os
import pathlib
import time

import pytest

import pyfltr.cli.main
import pyfltr.command.markdownlint_cache
import pyfltr.command.process
import pyfltr.file_lock


def _set_age_days(path: pathlib.Path, days: float, now: float) -> None:
    timestamp = now - days * 24 * 60 * 60
    os.utime(path, (timestamp, timestamp))


def test_prune_legacy_environments_removes_only_expired_targets(tmp_path: pathlib.Path) -> None:
    cache_dir = tmp_path / "markdownlint"
    cache_dir.mkdir()
    now = time.time()

    old_digest = cache_dir / ("a" * 64)
    recent_digest = cache_dir / ("b" * 64)
    old_install = cache_dir / "install-1234"
    recent_install = cache_dir / "install-5678"
    other_dir = cache_dir / "unrelated"
    upper_digest = cache_dir / ("F" * 64)
    old_file = cache_dir / ("c" * 64)
    symlink_target = tmp_path / "external-target"
    symlink_target.mkdir()
    (symlink_target / "keep.txt").write_text("keep", encoding="utf-8")
    symlink_entry = cache_dir / ("d" * 64)

    for directory, age in [
        (old_digest, 8),
        (recent_digest, 6),
        (old_install, 9),
        (recent_install, 1),
        (other_dir, 30),
        (upper_digest, 30),
    ]:
        directory.mkdir()
        (directory / "marker").write_text("x", encoding="utf-8")
        _set_age_days(directory, age, now)

    old_file.write_text("not a dir", encoding="utf-8")
    _set_age_days(old_file, 30, now)
    symlink_created = True
    try:
        symlink_entry.symlink_to(symlink_target, target_is_directory=True)
    except OSError:
        symlink_created = False

    pyfltr.command.markdownlint_cache.prune_legacy_environments(cache_dir)

    assert not old_digest.exists()
    assert not old_install.exists()
    assert recent_digest.is_dir()
    assert recent_install.is_dir()
    assert other_dir.is_dir()
    assert upper_digest.is_dir()
    assert old_file.is_file()
    if symlink_created:
        assert symlink_entry.is_symlink()
    assert (symlink_target / "keep.txt").read_text(encoding="utf-8") == "keep"


def test_prune_legacy_environments_skips_when_install_lock_is_held(tmp_path: pathlib.Path) -> None:
    cache_dir = tmp_path / "markdownlint"
    cache_dir.mkdir()
    old_digest = cache_dir / ("e" * 64)
    old_digest.mkdir()
    _set_age_days(old_digest, 10, time.time())

    lock = pyfltr.file_lock.FileLock(cache_dir / ".install.lock")
    assert lock.try_acquire()
    try:
        pyfltr.command.markdownlint_cache.prune_legacy_environments(cache_dir)
        assert old_digest.is_dir()
    finally:
        lock.release()

    pyfltr.command.markdownlint_cache.prune_legacy_environments(cache_dir)
    assert not old_digest.exists()


def test_prune_legacy_environments_skips_junction_and_ignores_errors(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_dir = tmp_path / "markdownlint"
    cache_dir.mkdir()
    junction_dir = cache_dir / ("f" * 64)
    junction_dir.mkdir()
    error_dir = cache_dir / ("0" * 64)
    error_dir.mkdir()
    removable_dir = cache_dir / ("1" * 64)
    removable_dir.mkdir()
    now = time.time()
    for path in (junction_dir, error_dir, removable_dir):
        _set_age_days(path, 10, now)

    monkeypatch.setattr(os.path, "isjunction", lambda path: pathlib.Path(path) == junction_dir)

    real_rmtree = pyfltr.command.markdownlint_cache.shutil.rmtree

    def flaky_rmtree(path: pathlib.Path) -> None:
        if pathlib.Path(path) == error_dir:
            raise PermissionError("busy")
        real_rmtree(path)

    monkeypatch.setattr(pyfltr.command.markdownlint_cache.shutil, "rmtree", flaky_rmtree)

    pyfltr.command.markdownlint_cache.prune_legacy_environments(cache_dir)

    assert junction_dir.is_dir()
    assert error_dir.is_dir()
    assert not removable_dir.exists()


def test_markdownlint_run_prunes_legacy_cache_and_keeps_recent(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "sample.md"
    target.write_text("# Sample\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\nmarkdownlint = true\n", encoding="utf-8")

    cache_dir = pyfltr.command.markdownlint_cache.default_cache_dir()
    cache_dir.mkdir(parents=True)
    now = time.time()
    old_env = cache_dir / ("a" * 64)
    recent_env = cache_dir / ("b" * 64)
    old_env.mkdir()
    recent_env.mkdir()
    _set_age_days(old_env, 10, now)
    _set_age_days(recent_env, 2, now)

    monkeypatch.setattr(
        pyfltr.command.process,
        "run_process_loop",
        lambda argv, *_args, **_kwargs: pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=argv, returncode=0, stdout="", timeout_exceeded=False
        ),
    )

    rc = pyfltr.cli.main.run(
        ["run", str(target), "--work-dir", str(tmp_path), "--commands=markdownlint", "--no-fix", "--no-cache"]
    )

    assert rc == 0
    assert not old_env.exists()
    assert recent_env.is_dir()


def test_markdownlint_run_prunes_platform_cache_even_with_pyfltr_cache_dir(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "sample.md"
    target.write_text("# Sample\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\nmarkdownlint = true\n", encoding="utf-8")

    platform_cache_root = tmp_path / "platform-cache" / "pyfltr"
    legacy_dir = platform_cache_root / "markdownlint"
    legacy_dir.mkdir(parents=True)
    now = time.time()
    old_env = legacy_dir / ("a" * 64)
    recent_env = legacy_dir / ("b" * 64)
    old_env.mkdir()
    recent_env.mkdir()
    _set_age_days(old_env, 10, now)
    _set_age_days(recent_env, 2, now)

    monkeypatch.delenv(pyfltr.command.markdownlint_cache.CACHE_DIR_ENV, raising=False)
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(tmp_path / "other-pyfltr-cache"))
    monkeypatch.setattr(
        pyfltr.command.markdownlint_cache.platformdirs,
        "user_cache_dir",
        lambda *_args, **_kwargs: str(platform_cache_root),
    )
    monkeypatch.setattr(
        pyfltr.command.process,
        "run_process_loop",
        lambda argv, *_args, **_kwargs: pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=argv, returncode=0, stdout="", timeout_exceeded=False
        ),
    )

    rc = pyfltr.cli.main.run(
        ["run", str(target), "--work-dir", str(tmp_path), "--commands=markdownlint", "--no-fix", "--no-cache"]
    )

    assert rc == 0
    assert not old_env.exists()
    assert recent_env.is_dir()
