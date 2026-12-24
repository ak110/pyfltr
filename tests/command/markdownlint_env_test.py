import datetime as dt
import json
import os
import pathlib
import subprocess
import time
import types
import typing

import pytest

import pyfltr.cli.main
import pyfltr.cli.mcp_run_tools
import pyfltr.command.markdownlint_env
import pyfltr.command.process
import pyfltr.file_lock


@pytest.fixture
def _environment(tmp_path: pathlib.Path) -> pyfltr.command.markdownlint_env.MarkdownlintEnvironment:
    return pyfltr.command.markdownlint_env.MarkdownlintEnvironment(
        tmp_path / "cache" / "patched",
        {"minimum-release-age": 1440},
        tmp_path,
    )


@pytest.mark.parametrize(("os_name", "suffix"), [("nt", ".cmd"), ("posix", "")])
def test_executable_uses_platform_shim(
    _environment: pyfltr.command.markdownlint_env.MarkdownlintEnvironment,
    monkeypatch: pytest.MonkeyPatch,
    os_name: str,
    suffix: str,
) -> None:
    monkeypatch.setattr(pyfltr.command.markdownlint_env, "os", types.SimpleNamespace(name=os_name))
    assert _environment.executable == str(_environment.root / "node_modules" / ".bin" / f"markdownlint-cli2{suffix}")


@pytest.mark.parametrize("failure", ["nonzero", "unapplied", "capacity"])
def test_failed_install_is_retried_and_completed_install_is_reused(
    _environment: pyfltr.command.markdownlint_env.MarkdownlintEnvironment,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    attempts: list[list[str]] = []

    def install(
        argv: list[str], env: dict[str, str], **kwargs: typing.Any
    ) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
        del env
        attempts.append(argv)
        stage = pathlib.Path(argv[argv.index("--dir") + 1])
        assert stage == _environment.root
        failed_attempt = len(attempts) == 1
        assert kwargs["cwd"] == _environment.cwd
        assert (stage / "braces-3.0.3.patch").read_bytes() == pyfltr.command.markdownlint_env.PATCH_PATH.read_bytes()
        manifest = json.loads((stage / "package.json").read_text())
        assert manifest["pnpm"]["patchedDependencies"] == {"braces@3.0.3": "braces-3.0.3.patch"}
        assert manifest["dependencies"] == {"markdownlint-cli2": "latest"}
        assert argv[argv.index("--dir") + 2] == "install"
        assert "markdownlint-cli2" not in argv
        assert (stage / "pnpm-workspace.yaml").is_file()
        if not failed_attempt or failure == "capacity":
            (stage / "pnpm-lock.yaml").write_text(
                "patchedDependencies:\n  braces@3.0.3:\n    hash: applied\n", encoding="utf-8"
            )
        if not failed_attempt or failure in {"unapplied", "capacity"}:
            executable = stage / pathlib.Path(_environment.executable).relative_to(_environment.root)
            executable.parent.mkdir(parents=True, exist_ok=True)
            executable.write_text("completed", encoding="utf-8")
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=argv,
            returncode=1 if failed_attempt and failure == "nonzero" else 0,
            stdout="install",
            timeout_exceeded=False,
        )

    monkeypatch.setattr(pyfltr.command.process, "run_process_loop", install)
    capacity = pyfltr.command.markdownlint_env.CACHE_MAX_BYTES
    if failure == "capacity":
        monkeypatch.setattr(pyfltr.command.markdownlint_env, "CACHE_MAX_BYTES", 0)
    with pytest.raises(ValueError, match="pnpm"):
        pyfltr.command.markdownlint_env.ensure_environment(_environment, timeout=30)
    assert not _environment.root.exists()
    assert not list(_environment.root.parent.glob("install-*"))
    monkeypatch.setattr(pyfltr.command.markdownlint_env, "CACHE_MAX_BYTES", capacity)
    pyfltr.command.markdownlint_env.ensure_environment(_environment, timeout=30)
    monkeypatch.setattr(pyfltr.command.markdownlint_env, "CACHE_MAX_BYTES", 0)
    pyfltr.command.markdownlint_env.ensure_environment(_environment, timeout=30)
    assert pathlib.Path(_environment.executable).read_text() == "completed"
    assert len(attempts) == 2
    assert "--config.minimum-release-age=1440" in attempts[-1]
    assert attempts[-1][-2:] == ["--config.frozen-lockfile=false", "--config.enableGlobalVirtualStore=false"]


@pytest.mark.skipif(os.name != "nt", reason="ジャンクションはWindowsだけにある")
def test_broken_junction_left_in_another_environment_does_not_block_install(
    _environment: pyfltr.command.markdownlint_env.MarkdownlintEnvironment, monkeypatch: pytest.MonkeyPatch
) -> None:
    leftover = _environment.root.parent / ("a" * 64)
    leftover.mkdir(parents=True)
    moved = leftover / "moved"
    moved.mkdir()
    subprocess.run(["cmd", "/c", "mklink", "/J", str(leftover / "linked"), str(moved)], check=True, capture_output=True)
    moved.rmdir()

    def install(argv: list[str], *_args: typing.Any, **_kwargs: typing.Any) -> typing.Any:
        (_environment.root / "pnpm-lock.yaml").write_text(
            "patchedDependencies:\n  braces@3.0.3:\n    hash: applied\n", encoding="utf-8"
        )
        executable = pathlib.Path(_environment.executable)
        executable.parent.mkdir(parents=True)
        executable.touch()
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(args=argv, returncode=0, stdout="")

    monkeypatch.setattr(pyfltr.command.process, "run_process_loop", install)
    pyfltr.command.markdownlint_env.ensure_environment(_environment, timeout=30)

    assert pathlib.Path(_environment.executable).is_file()


def _fake_pnpm_path(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if os.name == "nt":
        target = bin_dir / "pnpm.cmd"
        target.write_text("")
    else:
        target = bin_dir / "pnpm"
        target.write_text("")
        target.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    return bin_dir


@pytest.mark.parametrize("outcome", ["json", "nonzero", "timeout"])
def test_read_settings_resolves_pnpm_and_keeps_streams(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, outcome: str
) -> None:
    module = pyfltr.command.markdownlint_env
    bin_dir = _fake_pnpm_path(tmp_path, monkeypatch)
    calls: list[tuple[list[str], dict[str, typing.Any]]] = []

    def run(argv: list[str], **kwargs: typing.Any) -> subprocess.CompletedProcess[str]:
        calls.append((argv, kwargs))
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])
        return subprocess.CompletedProcess(
            argv,
            0 if outcome == "json" else 1,
            stdout='{"minimum-release-age": 1440}',
            stderr="config error",
        )

    monkeypatch.setattr(module.subprocess, "run", run)
    if outcome == "json":
        assert module.resolve_environment(tmp_path).settings == {"minimum-release-age": 1440}
    else:
        with pytest.raises(ValueError, match="config error" if outcome == "nonzero" else "pnpm") as exc_info:
            module.resolve_environment(tmp_path)
        assert "取得環境を解決できません" in str(exc_info.value)
    argv, kwargs = calls[0]
    # Windowsで裸の名前を起動できないため、PATH上の実体を絶対パスで渡す。
    assert pathlib.Path(argv[0]).parent == bin_dir
    assert pathlib.Path(argv[0]).stem == "pnpm"
    assert argv[1:] == ["config", "list", "--json"]
    assert kwargs["cwd"] == tmp_path
    assert kwargs["capture_output"] is True
    assert kwargs["timeout"] == 30


def test_resource_and_settings_select_separate_environments(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    module = pyfltr.command.markdownlint_env
    patch = tmp_path / "resource.patch"
    patch.write_text("patch-a", encoding="utf-8")
    monkeypatch.setattr(module, "PATCH_PATH", patch)
    settings = {"minimum-release-age": 1440}
    monkeypatch.setattr(module, "_read_settings", lambda *_args, **_kwargs: settings)
    now = [dt.datetime(2026, 10, 18, tzinfo=dt.UTC)]
    monkeypatch.setattr(module, "dt", types.SimpleNamespace(datetime=types.SimpleNamespace(now=lambda _tz: now[0]), UTC=dt.UTC))
    first = module.resolve_environment(tmp_path)
    patch.write_text("patch-b", encoding="utf-8")
    second = module.resolve_environment(tmp_path)
    settings["minimum-release-age"] = 2880
    third = module.resolve_environment(tmp_path)
    other = module.resolve_environment(tmp_path / "other")
    now[0] += dt.timedelta(days=1)
    next_day = module.resolve_environment(tmp_path)
    assert len({first.root, second.root, third.root, next_day.root}) == 4
    assert other.root == third.root
    assert other.cwd == tmp_path / "other"
    assert "dlx" not in first.root.parts


def test_reuse_prunes_only_owned_environments_older_than_retention(
    _environment: pyfltr.command.markdownlint_env.MarkdownlintEnvironment, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = pyfltr.command.markdownlint_env
    now = float(int(time.time()))
    monkeypatch.setattr(module.time, "time", lambda: now)
    executable = pathlib.Path(_environment.executable)
    executable.parent.mkdir(parents=True)
    executable.write_text("completed", encoding="utf-8")
    (_environment.root / "pnpm-lock.yaml").write_text("patchedDependencies:\n  braces@3.0.3: applied\n", encoding="utf-8")
    (_environment.root / ".ready").touch()
    parent = _environment.root.parent
    cases = [
        ("a" * 64, 1, True),
        ("b" * 64, 2, True),
        ("c" * 64, 6, True),
        ("d" * 64, 7, True),
        ("e" * 64, 8, False),
        ("install-old", 8, False),
        ("install-recent", 1, True),
        ("unowned", 8, True),
    ]
    for name, days, _kept in cases:
        candidate = parent / name
        candidate.mkdir()
        (candidate / "file").write_text("data", encoding="utf-8")
        timestamp = now - days * 24 * 60 * 60
        os.utime(candidate, (timestamp, timestamp))
    old_timestamp = now - 8 * 24 * 60 * 60
    os.utime(_environment.root, (old_timestamp, old_timestamp))
    module.ensure_environment(_environment, timeout=None)
    assert executable.is_file()
    assert _environment.root.stat().st_mtime > now - module.CACHE_RETENTION_SECONDS
    for name, _days, kept in cases:
        assert (parent / name).exists() == kept


@pytest.mark.parametrize("entry", ["cli", "mcp"])
@pytest.mark.parametrize(
    ("global_timeout", "tool_timeout", "effective_timeout"), [(17, -1, 17.0), (17, 0, None), (17, 9, 9.0), (0, -1, None)]
)
@pytest.mark.asyncio
async def test_acquisition_failure_reaches_cli_and_mcp_and_retry_succeeds(
    entry: str,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    global_timeout: int,
    tool_timeout: int,
    effective_timeout: float | None,
) -> None:
    target = tmp_path / "sample.md"
    target.write_text("# Sample\n", encoding="utf-8")
    tool_setting = "" if tool_timeout == -1 else f"markdownlint-timeout = {tool_timeout}\n"
    (tmp_path / "pyproject.toml").write_text(
        f"[tool.pyfltr]\nmarkdownlint = true\ncommand-timeout = {global_timeout}\n{tool_setting}",
        encoding="utf-8",
    )
    environment = pyfltr.command.markdownlint_env.MarkdownlintEnvironment(tmp_path / "env", {}, tmp_path)
    monkeypatch.setattr(pyfltr.command.markdownlint_env, "resolve_environment", lambda *_args, **_kwargs: environment)
    acquired = False
    calls: list[list[str]] = []

    prepared: list[float | None] = []

    def prepare(*_args: typing.Any, **kwargs: typing.Any) -> None:
        assert kwargs["timeout"] == effective_timeout
        prepared.append(kwargs["timeout"])
        if not acquired:
            raise ValueError("導入失敗。pnpmの設定を確認して再実行してください。")

    def run(
        argv: list[str], *_args: typing.Any, **_kwargs: typing.Any
    ) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
        calls.append(argv)
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=argv, returncode=0, stdout="", timeout_exceeded=False
        )

    monkeypatch.setattr(pyfltr.command.markdownlint_env, "ensure_environment", prepare)
    monkeypatch.setattr(pyfltr.command.process, "run_process_loop", run)
    for expected in ["resolution_failed", "succeeded"]:
        if entry == "cli":
            rc = pyfltr.cli.main.run(
                [
                    "run",
                    str(target),
                    "--work-dir",
                    str(tmp_path),
                    "--commands=markdownlint",
                    "--no-fix",
                    "--no-cache",
                    "--output-format=jsonl",
                    "--no-quiet",
                ]
            )
            records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
            command = next(record for record in reversed(records) if record.get("kind") == "command")
            assert command["status"] == expected
            assert rc == (1 if not acquired else 0)
        else:
            result = await pyfltr.cli.mcp_run_tools.tool_run(
                paths=["sample.md"], commands=["markdownlint"], work_dir=str(tmp_path), no_fix=True, no_cache=True
            )
            assert result.commands[0].status == expected
        if not acquired:
            assert not calls
        acquired = True
    assert calls and pathlib.Path(calls[-1][0]) == pathlib.Path(environment.executable)
    assert len(prepared) == 3


def test_incomplete_install_is_not_reused_or_removed_while_locked(
    _environment: pyfltr.command.markdownlint_env.MarkdownlintEnvironment, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = pyfltr.command.markdownlint_env
    executable = pathlib.Path(_environment.executable)
    executable.parent.mkdir(parents=True)
    executable.touch()
    (_environment.root / "pnpm-lock.yaml").write_text("patchedDependencies:\n  braces@3.0.3: applied\n", encoding="utf-8")
    lock = pyfltr.file_lock.FileLock(_environment.root.parent / ".install.lock")
    assert lock.try_acquire()
    try:
        with pytest.raises(ValueError, match="タイムアウト"):
            module.ensure_environment(_environment, timeout=0.001)
        assert executable.is_file()
    finally:
        lock.release()

    def install(
        argv: list[str], *_args: typing.Any, **_kwargs: typing.Any
    ) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
        assert not executable.exists()
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(args=argv, returncode=1, stdout="retry")

    monkeypatch.setattr(pyfltr.command.process, "run_process_loop", install)
    with pytest.raises(ValueError, match="retry"):
        module.ensure_environment(_environment, timeout=1)
    assert not _environment.root.exists()
