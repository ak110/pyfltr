import collections.abc
import contextlib
import json
import os
import pathlib
import subprocess
import sys
import textwrap
import threading
import time

import pytest

import pyfltr.command.core_
import pyfltr.command.mypy_cache
import pyfltr.command.process
import pyfltr.config.config
import pyfltr.run_options
import pyfltr.user_cache
import pyfltr.warnings_
from tests.execution_request_helper import make_request


def _git(cwd: pathlib.Path, *args: str) -> None:
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    env.update(
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.com",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.com",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
    )
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True, capture_output=True)


def _make_repository(path: pathlib.Path) -> pathlib.Path:
    path.mkdir(parents=True)
    _git(path, "init", "-q")
    (path / "sub").mkdir()
    (path / "sub" / "a.py").write_text("x = 1\n", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-q", "-m", "init")
    return path


def _params(arguments: list[str]) -> pyfltr.command.core_.ExecutionParams:
    config = pyfltr.config.config.create_default_config()
    prefix = ["mypy"]
    return pyfltr.command.core_.ExecutionParams(
        command_info=config.commands["mypy"],
        targets=[],
        commandline_prefix=prefix,
        commandline=[*prefix, *arguments],
        cache_commandline=[],
        additional_args=[],
        fix_mode=False,
        fix_args=None,
    )


def _injected(params: pyfltr.command.core_.ExecutionParams) -> list[str]:
    return [argument for argument in params.commandline if argument.startswith("--cache-dir=")]


class TestDefaultCacheDir:
    def test_separates_worktrees_of_same_repository(self, tmp_path: pathlib.Path) -> None:
        main = _make_repository(tmp_path / "repo")
        _git(main, "worktree", "add", "-q", str(tmp_path / "wt"))
        first = pyfltr.command.mypy_cache.default_cache_dir(main)
        second = pyfltr.command.mypy_cache.default_cache_dir(tmp_path / "wt")
        assert first != second
        assert first.parent == second.parent
        assert first.is_relative_to(pyfltr.user_cache.default_cache_root())

    def test_differs_between_subprojects_and_repositories(self, tmp_path: pathlib.Path) -> None:
        repo = _make_repository(tmp_path / "repo")
        other = _make_repository(tmp_path / "other")
        values = {
            pyfltr.command.mypy_cache.default_cache_dir(repo),
            pyfltr.command.mypy_cache.default_cache_dir(repo / "sub"),
            pyfltr.command.mypy_cache.default_cache_dir(other),
        }
        assert len(values) == 3

    def test_outside_git_uses_cwd(self, tmp_path: pathlib.Path) -> None:
        first = tmp_path / "a"
        second = tmp_path / "b"
        first.mkdir()
        second.mkdir()
        assert pyfltr.command.mypy_cache.default_cache_dir(first) != pyfltr.command.mypy_cache.default_cache_dir(second)


class TestApply:
    def test_injects_default_when_not_explicit(self, tmp_path: pathlib.Path) -> None:
        params = pyfltr.command.mypy_cache.apply(_params(["a.py"]), {}, cwd=tmp_path)
        expected = pyfltr.command.mypy_cache.default_cache_dir(tmp_path)
        assert params.commandline == ["mypy", f"--cache-dir={expected}", "a.py"]
        assert params.cache_lock_target == expected.resolve()

    @pytest.mark.parametrize(
        "arguments",
        [["--cache-dir=explicit", "a.py"], ["--cache-dir", "explicit", "a.py"]],
    )
    def test_respects_command_line(self, tmp_path: pathlib.Path, arguments: list[str]) -> None:
        params = pyfltr.command.mypy_cache.apply(_params(arguments), {}, cwd=tmp_path)
        assert params.commandline == ["mypy", *arguments]
        assert params.cache_lock_target == (tmp_path / "explicit").resolve()

    def test_respects_environment(self, tmp_path: pathlib.Path) -> None:
        env = {"MYPY_CACHE_DIR": str(tmp_path / "env")}
        params = pyfltr.command.mypy_cache.apply(_params(["a.py"]), env, cwd=tmp_path)
        assert not _injected(params)
        assert params.cache_lock_target == (tmp_path / "env").resolve()

    def test_blank_environment_is_not_explicit(self, tmp_path: pathlib.Path) -> None:
        params = pyfltr.command.mypy_cache.apply(_params(["a.py"]), {"MYPY_CACHE_DIR": "  "}, cwd=tmp_path)
        assert _injected(params)

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("mypy.ini", "[mypy]\ncache_dir = from_config\n"),
            (".mypy.ini", "[mypy]\ncache_dir = from_config\n"),
            ("pyproject.toml", '[tool.mypy]\ncache_dir = "from_config"\n'),
            ("setup.cfg", "[mypy]\ncache_dir = from_config\n"),
        ],
    )
    def test_respects_config_file(self, tmp_path: pathlib.Path, name: str, content: str) -> None:
        (tmp_path / name).write_text(content, encoding="utf-8")
        params = pyfltr.command.mypy_cache.apply(_params(["a.py"]), {}, cwd=tmp_path)
        assert not _injected(params)
        assert params.cache_lock_target == (tmp_path / "from_config").resolve()

    def test_config_without_mypy_section_in_shared_file_is_skipped(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\n', encoding="utf-8")
        (tmp_path / "setup.cfg").write_text("[mypy]\ncache_dir = from_cfg\n", encoding="utf-8")
        params = pyfltr.command.mypy_cache.apply(_params(["a.py"]), {}, cwd=tmp_path)
        assert params.cache_lock_target == (tmp_path / "from_cfg").resolve()

    def test_config_search_stops_at_repository_root(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "mypy.ini").write_text("[mypy]\ncache_dir = outside\n", encoding="utf-8")
        repo = tmp_path / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "pkg").mkdir()
        params = pyfltr.command.mypy_cache.apply(_params(["a.py"]), {"HOME": str(tmp_path / "home")}, cwd=repo / "pkg")
        assert _injected(params)

    def test_config_found_in_parent_directory(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / ".git").mkdir()
        (tmp_path / "mypy.ini").write_text("[mypy]\ncache_dir = $MYPY_CONFIG_FILE_DIR/shared\n", encoding="utf-8")
        (tmp_path / "pkg").mkdir()
        params = pyfltr.command.mypy_cache.apply(_params(["a.py"]), {}, cwd=tmp_path / "pkg")
        assert not _injected(params)
        assert params.cache_lock_target == (tmp_path / "shared").resolve()

    def test_config_file_argument(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "custom.ini").write_text("[mypy]\ncache_dir = from_custom\n", encoding="utf-8")
        (tmp_path / "mypy.ini").write_text("[mypy]\ncache_dir = ignored\n", encoding="utf-8")
        params = pyfltr.command.mypy_cache.apply(_params(["--config-file=custom.ini", "a.py"]), {}, cwd=tmp_path)
        assert params.cache_lock_target == (tmp_path / "from_custom").resolve()

    def test_empty_config_file_argument_disables_config(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "mypy.ini").write_text("[mypy]\ncache_dir = ignored\n", encoding="utf-8")
        params = pyfltr.command.mypy_cache.apply(_params(["--config-file=", "a.py"]), {}, cwd=tmp_path)
        assert _injected(params)

    def test_precedence_matches_mypy(self, tmp_path: pathlib.Path) -> None:
        (tmp_path / "mypy.ini").write_text("[mypy]\ncache_dir = cC\n", encoding="utf-8")
        env = {"MYPY_CACHE_DIR": "cA"}
        with_cli = pyfltr.command.mypy_cache.apply(_params(["--cache-dir=cB", "a.py"]), env, cwd=tmp_path)
        without_cli = pyfltr.command.mypy_cache.apply(_params(["a.py"]), env, cwd=tmp_path)
        config_only = pyfltr.command.mypy_cache.apply(_params(["a.py"]), {}, cwd=tmp_path)
        assert with_cli.cache_lock_target == (tmp_path / "cB").resolve()
        assert without_cli.cache_lock_target == (tmp_path / "cA").resolve()
        assert config_only.cache_lock_target == (tmp_path / "cC").resolve()

    def test_devnull_is_not_locked(self, tmp_path: pathlib.Path) -> None:
        params = pyfltr.command.mypy_cache.apply(_params([f"--cache-dir={os.devnull}", "a.py"]), {}, cwd=tmp_path)
        assert params.cache_lock_target is None

    def test_arguments_after_separator_are_ignored(self, tmp_path: pathlib.Path) -> None:
        params = pyfltr.command.mypy_cache.apply(_params(["--", "--cache-dir=x"]), {}, cwd=tmp_path)
        assert _injected(params)


_HOLDER_SCRIPT = textwrap.dedent(
    """
    import os
    import pathlib
    import sys
    import time

    import pyfltr.command.mypy_cache

    with pyfltr.command.mypy_cache.hold(pathlib.Path(sys.argv[1])):
        print("held", os.getpid(), flush=True)
        if sys.argv[2] == "pipe":
            sys.stdin.readline()
        else:
            time.sleep(float(sys.argv[2]))
    """
)


@contextlib.contextmanager
def _holder(
    target: pathlib.Path, seconds: float | None, *, pyfltr_cache: pathlib.Path | None = None
) -> collections.abc.Generator[tuple[subprocess.Popen[str], int], None, None]:
    env = dict(os.environ)
    if pyfltr_cache is not None:
        env["PYFLTR_CACHE_DIR"] = str(pyfltr_cache)
        env["XDG_STATE_HOME"] = str(pyfltr_cache / "state")
        env["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = str(pyfltr_cache / "state")
    with subprocess.Popen(
        [sys.executable, "-c", _HOLDER_SCRIPT, str(target), "pipe" if seconds is None else str(seconds)],
        stdin=subprocess.PIPE if seconds is None else None,
        stdout=subprocess.PIPE,
        env=env,
        text=True,
    ) as proc:
        assert proc.stdout is not None
        # Windowsのuvのvenvでは`python.exe`が本体を子プロセスとして起動する。 pyfltr: allow-comment
        # このため`Popen.pid`はロックを持つpidと一致しない。 pyfltr: allow-comment
        marker, pid = proc.stdout.readline().split()
        assert marker == "held"
        try:
            yield proc, int(pid)
        finally:
            proc.kill()


def _seed_source(worktree: pathlib.Path) -> pathlib.Path:
    source = pyfltr.command.mypy_cache.default_cache_dir(worktree)
    source.mkdir(parents=True)
    (source / "mypy-data").write_text("warm", encoding="utf-8")
    (source / ".pyfltr-worktree.json").write_text(
        json.dumps({"worktree": str(worktree.resolve()), "fingerprint": "same"}), encoding="utf-8"
    )
    return source.resolve()


@pytest.mark.parametrize("same", [True, False])
def test_first_run_copies_only_matching_environment(tmp_path: pathlib.Path, same: bool) -> None:
    worktree = _make_repository(tmp_path / "repo")
    other = tmp_path / "new"
    _git(worktree, "worktree", "add", "-q", str(other))
    _seed_source(worktree)
    target = pyfltr.command.mypy_cache.default_cache_dir(other).resolve()
    with pyfltr.command.mypy_cache.hold(target):
        # pylint: disable=protected-access  # 実プロセスを起動せず、複写の判定だけを固定する。
        pyfltr.command.mypy_cache._seed_and_clean(target, "same" if same else "different")
    assert (target / "mypy-data").is_file() is same


def test_seed_and_cleanup_do_not_touch_cache_held_by_another_process(tmp_path: pathlib.Path) -> None:
    main = _make_repository(tmp_path / "repo")
    origin = tmp_path / "origin"
    destination = tmp_path / "destination"
    _git(main, "worktree", "add", "-q", str(origin))
    _git(main, "worktree", "add", "-q", str(destination))
    source = _seed_source(origin)
    target = pyfltr.command.mypy_cache.default_cache_dir(destination).resolve()

    # pylint: disable=protected-access  # 競合中に複写・削除しない処理を実プロセスの排他で調べる。
    with _holder(source, None) as (holder, _pid):
        with pyfltr.command.mypy_cache.hold(target):
            pyfltr.command.mypy_cache._seed_and_clean(target, "same")
            assert not (target / "mypy-data").exists()
            _git(main, "worktree", "remove", str(origin))
            pyfltr.command.mypy_cache._seed_and_clean(target, "same")
            assert source.is_dir()
        assert holder.stdin is not None
        holder.stdin.close()
        assert holder.wait(timeout=10) == 0

    with pyfltr.command.mypy_cache.hold(target):
        pyfltr.command.mypy_cache._seed_and_clean(target, "same")
    assert set(source.iterdir()) == {pyfltr.command.mypy_cache.cache_lock_path(source).parent}
    assert set(target.iterdir()) == {pyfltr.command.mypy_cache.cache_lock_path(target).parent}


class TestHold:
    @pytest.mark.skipif(sys.platform == "win32", reason="親ディレクトリの書込権限をPOSIXのモードで制限する")
    def test_existing_cache_with_read_only_parent(self, tmp_path: pathlib.Path) -> None:
        parent = tmp_path / "parent"
        cache = parent / "cache"
        cache.mkdir(parents=True)
        parent.chmod(0o555)
        try:
            if os.access(parent, os.W_OK):
                pytest.skip("実行ユーザーが書込モードを無視できる")
            with pyfltr.command.mypy_cache.hold(cache):
                (cache / "mypy-data").touch()
            assert (cache / "mypy-data").is_file()
            assert pyfltr.command.mypy_cache.cache_lock_path(cache).is_file()
        finally:
            parent.chmod(0o755)

    def test_waits_for_other_process_and_warns(self, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
        target = tmp_path / "cache"
        monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "caller-state"))
        monkeypatch.setenv("WIN_PD_OVERRIDE_LOCAL_APPDATA", str(tmp_path / "caller-state"))
        with _holder(target, None, pyfltr_cache=tmp_path / "other-pyfltr-cache") as (holder, holder_pid):
            polls = 0

            def release_holder_while_waiting() -> bool:
                nonlocal polls
                polls += 1
                # 1回目は警告の直前、取得の直後にも1回呼ばれるため、3回目で待機の継続を確かめられる。 pyfltr: allow-comment
                if polls == 3:
                    assert holder.stdin is not None
                    holder.stdin.close()
                return False

            with pyfltr.command.mypy_cache.hold(target, should_abort=release_holder_while_waiting):
                assert polls >= 3, "保持者が解放する前に保存先を取得した"
            assert holder.wait(timeout=10) == 0
        warnings = [w for w in pyfltr.warnings_.collected_warnings() if w["source"] == "mypy-cache-lock"]
        assert len(warnings) == 1
        assert str(target) in warnings[0]["message"]
        assert f"pid={holder_pid}" in warnings[0]["message"]
        assert pyfltr.command.mypy_cache.cache_lock_path(target).is_file()
        assert set(tmp_path.iterdir()) == {target}
        assert not (tmp_path / "caller-state").exists()
        assert not (tmp_path / "other-pyfltr-cache" / "state").exists()

    def test_different_targets_do_not_wait(self, tmp_path: pathlib.Path) -> None:
        with _holder(tmp_path / "first", 30, pyfltr_cache=tmp_path / "other-pyfltr-cache"):
            started = time.monotonic()
            with pyfltr.command.mypy_cache.hold(tmp_path / "second"):
                pass
            assert time.monotonic() - started < 5
        assert not pyfltr.warnings_.collected_warnings()

    def test_abort_while_waiting_and_lock_released_by_dead_holder(self, tmp_path: pathlib.Path) -> None:
        target = tmp_path / "cache"
        with (
            _holder(target, 30),
            pytest.raises(pyfltr.command.process.InterruptedExecution),
            pyfltr.command.mypy_cache.hold(target, should_abort=lambda: True),
        ):
            pytest.fail("待機を取り消した場合はブロック本体を実行しない")
        started = time.monotonic()
        with pyfltr.command.mypy_cache.hold(target):
            pass
        assert time.monotonic() - started < 5

    def test_termination_request_stops_waiting(self, tmp_path: pathlib.Path) -> None:
        target = tmp_path / "cache"
        outcome: list[str] = []
        waiting = threading.Event()

        def mark_waiting() -> bool:
            waiting.set()
            return False

        def wait() -> None:
            try:
                with pyfltr.command.mypy_cache.hold(target, should_abort=mark_waiting):
                    outcome.append("acquired")
            except pyfltr.command.process.InterruptedExecution:
                outcome.append("interrupted")

        with _holder(target, 30):
            waiter = threading.Thread(target=wait)
            waiter.start()
            assert waiting.wait(timeout=10)
            pyfltr.command.process.terminate_active_processes()
            waiter.join(timeout=10)
        assert outcome == ["interrupted"]

    def test_threads_in_same_process_run_one_at_a_time_without_warning(self, tmp_path: pathlib.Path) -> None:
        target = tmp_path / "cache"
        active = 0
        peak = 0
        guard = threading.Lock()

        def work() -> None:
            nonlocal active, peak
            with pyfltr.command.mypy_cache.hold(target):
                with guard:
                    active += 1
                    peak = max(peak, active)
                time.sleep(0.3)
                with guard:
                    active -= 1

        threads = [threading.Thread(target=work) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert peak == 1
        assert not pyfltr.warnings_.collected_warnings()


@pytest.mark.parametrize(
    ("returncode", "timed_out", "output", "fingerprint"),
    [
        (0, False, "Success", "same"),
        (1, False, "sample.py:1: error: Incompatible types", "same"),
        (1, False, "sample.py:1: error: INTERNAL ERROR --", None),
        (2, False, "sample.py:1: error: INTERNAL ERROR --", None),
        (1, True, "", None),
    ],
)
def test_only_finished_analyses_leave_a_seed_fingerprint(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    returncode: int,
    timed_out: bool,
    output: str,
    fingerprint: str | None,
) -> None:
    worktree = _make_repository(tmp_path / "repo")
    target = pyfltr.command.mypy_cache.default_cache_dir(worktree)
    config = pyfltr.config.config.create_default_config()
    request = make_request("mypy", config.commands["mypy"], config, {}, [], 0.0, pyfltr.run_options.RunOptions(), cwd=worktree)
    monkeypatch.setattr(pyfltr.command.mypy_cache, "_dependency_fingerprint", lambda _: "same")
    finished = pyfltr.command.process.CompletedProcessWithTimeoutInfo(
        args=["mypy"], returncode=returncode, stdout=output, timeout_exceeded=timed_out
    )
    monkeypatch.setattr(pyfltr.command.process, "run_process", lambda _: finished)
    with pyfltr.command.mypy_cache.hold(target):
        assert pyfltr.command.mypy_cache.run_with_default_cache(request, target, worktree) is finished
    assert json.loads((target / ".pyfltr-worktree.json").read_text(encoding="utf-8"))["fingerprint"] == fingerprint
