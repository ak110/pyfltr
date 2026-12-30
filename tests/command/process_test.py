import collections.abc
import concurrent.futures
import contextlib
import os
import pathlib
import signal
import subprocess
import sys
import textwrap
import threading
import time
import typing

import psutil
import pytest

import pyfltr.command.core_
import pyfltr.command.dispatcher
import pyfltr.command.env
import pyfltr.command.glab
import pyfltr.command.mise
import pyfltr.command.only_failed
import pyfltr.command.process
import pyfltr.command.runner
import pyfltr.command.slow_tests
import pyfltr.command.subprojects
import pyfltr.command.targets
import pyfltr.command.tool_resolution
import pyfltr.command.two_step.base
import pyfltr.command.two_step.prettier
import pyfltr.command.two_step.ruff
import pyfltr.config.config
import pyfltr.config.model
import pyfltr.paths
import pyfltr.run_options
import pyfltr.state.cache
import pyfltr.state.only_failed
import pyfltr.tools
import pyfltr.warnings_

_SLEEP_BEYOND_TEST_TIMEOUT = "import time; time.sleep(300)"


def test_run_subprocess_file_not_found_returns_127() -> None:
    result = pyfltr.command.process.run_subprocess(
        ["this-command-definitely-does-not-exist-xyz-1234"],
        env={"PATH": "/nonexistent"},
    )
    assert result.returncode == 127
    assert "見つかりません" in result.stdout


def test_wait_for_exit_returns_running_process() -> None:
    with subprocess.Popen([sys.executable, "-c", _SLEEP_BEYOND_TEST_TIMEOUT]) as proc:
        try:
            target = psutil.Process(proc.pid)
            assert pyfltr.command.process.wait_for_exit([target], timeout=0.1) == [target]
        finally:
            proc.kill()


_LEADER_THREAD_EXITS = """import ctypes
import signal
import threading
import time

signal.signal(signal.SIGTERM, signal.SIG_IGN)
threading.Thread(target=time.sleep, args=(300,)).start()
ctypes.CDLL(None).pthread_exit(None)
"""


@pytest.mark.skipif(sys.platform != "linux", reason="主スレッドだけを終えたプロセスの状態はOSごとに異なる")
def test_stop_processes_kills_process_whose_main_thread_exited() -> None:
    with subprocess.Popen([sys.executable, "-c", _LEADER_THREAD_EXITS]) as proc:
        try:
            target = psutil.Process(proc.pid)
            deadline = time.monotonic() + 15
            while target.status() != psutil.STATUS_ZOMBIE:
                assert time.monotonic() < deadline
                time.sleep(0.01)
            assert proc.poll() is None
            assert not pyfltr.command.process.stop_processes([target], timeout=5)
            proc.wait(timeout=5)
        finally:
            proc.kill()


class _FakePopen:
    last_args_holder: list[list[str]] = []

    def __init__(self, args: list[str], **kwargs: typing.Any) -> None:
        del kwargs  # Popen互換の追加引数を受け取るのみ
        _FakePopen.last_args_holder.append(list(args))
        self.returncode = 0
        self.stdout: typing.Iterator[str] = iter([])

    def __enter__(self) -> "_FakePopen":
        return self

    def __exit__(self, exc_type: typing.Any, exc: typing.Any, tb: typing.Any) -> None:
        del exc_type, exc, tb  # contextmanager互換の引数を受け取るのみ

    def wait(self) -> int:
        return self.returncode


@pytest.mark.skipif(os.name == "nt", reason="Windowsでは、PATHにない名前を起動しない")
def test_run_subprocess_keeps_original_name_when_unresolved(mocker) -> None:
    _FakePopen.last_args_holder = []
    mocker.patch("shutil.which", return_value=None)
    mocker.patch("pyfltr.command.process.subprocess.Popen", _FakePopen)

    pyfltr.command.process.run_subprocess(["missing-tool", "arg"], {"PATH": "/usr/bin"})

    assert _FakePopen.last_args_holder == [["missing-tool", "arg"]]


def test_run_subprocess_resolves_via_env_path(mocker, tmp_path: pathlib.Path, monkeypatch) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # WindowsのshUtil.whichはPATHEXTに列挙された拡張子で実行ファイルを判定するため、
    # ダミー実行ファイル名を`.exe`にする（POSIXでは実行属性0o755で判定される）。 pyfltr: allow-comment
    if os.name == "nt":
        target = bin_dir / "faketool.exe"
        target.write_text("")
    else:
        target = bin_dir / "faketool"
        target.write_text("")
        target.chmod(0o755)

    monkeypatch.setenv("PATH", "/nonexistent-pyfltr-test-path")

    _FakePopen.last_args_holder = []
    mocker.patch("pyfltr.command.process.subprocess.Popen", _FakePopen)

    pyfltr.command.process.run_subprocess(["faketool", "config", "--json"], {"PATH": str(bin_dir)})

    assert len(_FakePopen.last_args_holder) == 1
    resolved, *rest = _FakePopen.last_args_holder[0]
    assert os.path.normcase(resolved) == os.path.normcase(str(target)), "WindowsのwhichはPATHEXTの表記で拡張子を付ける"
    assert rest == ["config", "--json"]


def test_run_subprocess_does_not_mutate_commandline(mocker) -> None:
    _FakePopen.last_args_holder = []
    mocker.patch("shutil.which", return_value="/resolved/tool")
    mocker.patch("pyfltr.command.process.subprocess.Popen", _FakePopen)

    original = ["tool", "arg"]
    pyfltr.command.process.run_subprocess(original, {"PATH": "/usr/bin"})

    assert original == ["tool", "arg"]


@contextlib.contextmanager
def _registered_parent_with_child(script: str) -> collections.abc.Generator[tuple[subprocess.Popen[str], int, int], None, None]:
    with subprocess.Popen(
        [sys.executable, "-u", "-c", script],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    ) as proc:
        try:
            assert proc.stdout is not None
            parent_pid_str, child_pid_str = proc.stdout.readline().strip().split()
            with pyfltr.command.process.active_processes_lock:
                pyfltr.command.process.active_processes.append(proc)
            yield proc, int(parent_pid_str), int(child_pid_str)
        finally:
            with pyfltr.command.process.active_processes_lock:
                if proc in pyfltr.command.process.active_processes:
                    pyfltr.command.process.active_processes.remove(proc)
            # POSIX限定の経路（呼出元の試験はWindowsでスキップする）。型チェッカーの誤検知は局所コメントで抑止する。
            with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
                os.killpg(proc.pid, 9)  # type: ignore[attr-defined,unused-ignore]  # pyright: ignore[reportAttributeAccessIssue]  # ty: ignore  # pylint: disable=no-member


def _wait_gone(pids: list[int], *, timeout: float) -> list[int]:

    def _is_alive(pid: int) -> bool:
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        alive = [pid for pid in pids if _is_alive(pid)]
        if not alive:
            return []
        time.sleep(0.05)
    return [pid for pid in pids if _is_alive(pid)]


@pytest.mark.skipif(os.name == "nt", reason="POSIX 前提の killpg 経路を検証する")
def test_terminate_active_processes_kills_grandchild() -> None:
    script = textwrap.dedent(
        """
        import os, time
        r, w = os.pipe()
        pid = os.fork()
        if pid == 0:
            # child: pidをpipeへ書き、あとは待機する（stdoutへは書かない）。
            os.close(r)
            os.write(w, str(os.getpid()).encode())
            os.close(w)
            while True:
                time.sleep(1)
        else:
            # 親: childのpidを読み取り、自身とchildのpidを1行にまとめて出力する。
            os.close(w)
            child_pid = int(os.read(r, 64).decode())
            os.close(r)
            print(f"{os.getpid()} {child_pid}", flush=True)
            while True:
                time.sleep(1)
        """
    )
    with _registered_parent_with_child(script) as (_proc, parent_pid, child_pid):
        assert psutil.pid_exists(parent_pid)
        assert psutil.pid_exists(child_pid)

        pyfltr.command.process.terminate_active_processes(timeout=3.0)

        remaining = _wait_gone([parent_pid, child_pid], timeout=3.0)
        assert remaining == [], f"停止できなかったpid: {remaining}"


@pytest.mark.skipif(os.name == "nt", reason="POSIX 前提の killpg 経路を検証する")
@pytest.mark.parametrize("ignore_term", [False, True])
def test_terminate_active_processes_parent_exited_grandchild_remains(ignore_term: bool) -> None:
    script = textwrap.dedent(
        f"""
        import os, signal, time
        parent = os.getpid()
        if os.fork():
            os._exit(0)
        if {ignore_term}:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        print(parent, os.getpid(), flush=True)
        time.sleep(300)
        """
    )
    with _registered_parent_with_child(script) as (proc, _parent_pid, child_pid):
        proc.wait(timeout=2.0)
        assert psutil.pid_exists(child_pid), "孫プロセスが消えている"

        pyfltr.command.process.terminate_active_processes(timeout=0.1)

        remaining = _wait_gone([child_pid], timeout=3.0)
        assert remaining == [], f"停止できなかったpid: {remaining}"


def _make_env() -> dict[str, str]:
    return dict(os.environ)


@pytest.mark.skipif(os.name == "nt", reason="POSIXのグループID再利用を模擬する")
def test_stop_spares_reused_group_id(mocker) -> None:
    with subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True) as proc:
        proc.wait(timeout=10)
        send = mocker.patch("os.killpg")
        mocker.patch("psutil.pid_exists", side_effect=lambda pid: send.called and pid == proc.pid)
        pyfltr.command.process.kill_process_tree(proc, timeout=0)
    send.assert_called_once_with(proc.pid, signal.SIGTERM)


@pytest.mark.skipif(os.name == "nt", reason="POSIXのツール実行中に割り込む")
def test_keyboard_interrupt_during_shutdown(monkeypatch: pytest.MonkeyPatch) -> None:
    pids: list[int] = []
    killpg = os.killpg  # type: ignore[attr-defined,unused-ignore]  # pyright: ignore[reportAttributeAccessIssue]  # ty: ignore  # pylint: disable=no-member
    sent: list[int] = []

    def interrupt_shutdown(group: int, sig: int) -> None:
        killpg(group, sig)
        if sig == signal.SIGTERM:
            sent.append(group)
            os.kill(os.getpid(), signal.SIGINT)

    def interrupt(line: str) -> None:
        pids.append(int(line))
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "killpg", interrupt_shutdown)
    with pytest.raises(KeyboardInterrupt):
        pyfltr.command.process.run_subprocess(
            [
                sys.executable,
                "-c",
                "import os,signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); print(os.getpid(), flush=True); time.sleep(15)",
            ],
            _make_env(),
            on_output=interrupt,
        )
    assert sent == pids and pids
    assert not _wait_gone(pids, timeout=3)


def test_stop_during_worker_launch(monkeypatch: pytest.MonkeyPatch) -> None:
    started = threading.Event()
    resume = threading.Event()
    enter = subprocess.Popen.__enter__

    def pause(proc: subprocess.Popen[str]) -> subprocess.Popen[str]:
        started.set()
        assert resume.wait(timeout=10)
        return enter(proc)

    monkeypatch.setattr(subprocess.Popen, "__enter__", pause)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(
            pyfltr.command.process.run_subprocess, [sys.executable, "-c", "import time; time.sleep(12)"], _make_env()
        )
        try:
            assert started.wait(timeout=10)
            pyfltr.command.process.terminate_active_processes()
        finally:
            resume.set()
        with pytest.raises(pyfltr.command.process.InterruptedExecution):
            result.result(timeout=10)


@pytest.mark.skipif(os.name == "nt", reason="POSIX のプロセスグループを検証する")
def test_timeout_stops_child_holding_stdout(monkeypatch: pytest.MonkeyPatch) -> None:
    ready = threading.Event()
    setup_failed = threading.Event()
    run_timer = threading.Timer.run

    def start_when_ready(timer: threading.Timer) -> None:
        if not ready.wait(timeout=10):
            setup_failed.set()
            return
        run_timer(timer)

    monkeypatch.setattr(threading.Timer, "run", start_when_ready)
    script = """
import os, signal, time
if os.fork():
    time.sleep(30)
else:
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    print(os.getpid(), flush=True)
    time.sleep(15)
    print("finished child")
"""
    with subprocess.Popen([sys.executable, "-c", _SLEEP_BEYOND_TEST_TIMEOUT], start_new_session=True) as other:
        try:
            result = pyfltr.command.process.run_process_loop(
                [sys.executable, "-c", script], _make_env(), on_output=lambda _: ready.set(), timeout=0.1
            )
            assert other.poll() is None
        finally:
            other.kill()
    assert not setup_failed.is_set(), "子プロセスの準備が期限に間に合わなかった"
    assert result.returncode == 124
    assert result.timeout_exceeded
    assert "finished child" not in result.stdout
    assert not _wait_gone([int(result.stdout.splitlines()[0])], timeout=3.0)


def test_run_subprocess_no_timeout_returns_completed_normally() -> None:
    proc = pyfltr.command.process.run_subprocess(
        [sys.executable, "-c", "print('ok')"],
        _make_env(),
    )
    assert isinstance(proc, subprocess.CompletedProcess)
    assert proc.returncode == 0
    assert "ok" in proc.stdout


def test_run_subprocess_raises_timeout_when_exceeded() -> None:
    with pytest.raises(pyfltr.command.process.TimeoutExceededExecution) as exc_info:
        pyfltr.command.process.run_subprocess(
            [sys.executable, "-c", _SLEEP_BEYOND_TEST_TIMEOUT],
            _make_env(),
            timeout=0.1,
        )
    assert exc_info.value.timeout == 0.1
    assert exc_info.value.elapsed >= 0.1
    assert isinstance(exc_info.value.output, str)


def test_run_process_loop_wrapper_returns_failed_completed_process() -> None:
    proc = pyfltr.command.process.run_process_loop(
        [sys.executable, "-c", _SLEEP_BEYOND_TEST_TIMEOUT],
        _make_env(),
        timeout=0.1,
    )
    assert proc.returncode == pyfltr.command.process.TIMEOUT_RETURNCODE
    assert proc.returncode == 124
    assert proc.timeout_exceeded is True
    assert "Timeout exceeded after 0.1s" in proc.stdout
    assert "command-timeout" in proc.stdout


def test_run_process_loop_wrapper_passthrough_normal() -> None:
    proc = pyfltr.command.process.run_process_loop(
        [sys.executable, "-c", "print('ok')"],
        _make_env(),
        timeout=5.0,
    )
    assert proc.returncode == 0
    assert proc.timeout_exceeded is False
    assert "ok" in proc.stdout


def test_run_subprocess_interrupt_takes_priority_over_timeout() -> None:
    with pytest.raises(pyfltr.command.process.InterruptedExecution):
        pyfltr.command.process.run_subprocess(
            [sys.executable, "-c", "import time; time.sleep(2)"],
            _make_env(),
            is_interrupted=lambda: True,
            timeout=0.1,
        )


@pytest.mark.parametrize(
    ("returncode", "expected"),
    [
        (-9, True),
        (137, True),
        (0, False),
        (1, False),
        (124, False),
        (None, False),
    ],
)
def test_is_oom_returncode(returncode: int | None, expected: bool) -> None:
    assert pyfltr.command.process.is_oom_returncode(returncode) == expected


def _make_fake_run_subprocess(returncodes: list[int]) -> typing.Callable[..., subprocess.CompletedProcess[str]]:
    remaining = list(returncodes)

    def fake(commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any) -> subprocess.CompletedProcess[str]:
        rc = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return subprocess.CompletedProcess(args=commandline, returncode=rc, stdout="")

    return fake


def test_run_process_loop_retries_on_oom_and_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pyfltr.command.process,
        "run_subprocess",
        _make_fake_run_subprocess([137, 0]),
    )
    proc = pyfltr.command.process.run_process_loop(
        ["dummy"],
        _make_env(),
        retry_on_oom=True,
        retry_max_attempts=1,
    )
    assert proc.returncode == 0
    assert proc.retry_count == 1
    assert proc.timeout_exceeded is False


def test_run_process_loop_no_retry_when_retry_on_oom_false(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pyfltr.command.process,
        "run_subprocess",
        _make_fake_run_subprocess([137, 0]),
    )
    proc = pyfltr.command.process.run_process_loop(
        ["dummy"],
        _make_env(),
        retry_on_oom=False,
        retry_max_attempts=1,
    )
    assert proc.returncode == 137
    assert proc.retry_count == 0


def test_run_process_loop_no_retry_when_max_attempts_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pyfltr.command.process,
        "run_subprocess",
        _make_fake_run_subprocess([137, 0]),
    )
    proc = pyfltr.command.process.run_process_loop(
        ["dummy"],
        _make_env(),
        retry_on_oom=True,
        retry_max_attempts=0,
    )
    assert proc.returncode == 137
    assert proc.retry_count == 0


def test_run_process_loop_retries_up_to_max_attempts(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pyfltr.command.process,
        "run_subprocess",
        _make_fake_run_subprocess([137, 137, 137]),
    )
    proc = pyfltr.command.process.run_process_loop(
        ["dummy"],
        _make_env(),
        retry_on_oom=True,
        retry_max_attempts=2,
    )
    assert proc.returncode == 137
    assert proc.retry_count == 2


def test_run_process_loop_no_retry_on_non_oom_returncode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pyfltr.command.process,
        "run_subprocess",
        _make_fake_run_subprocess([1, 0]),
    )
    proc = pyfltr.command.process.run_process_loop(
        ["dummy"],
        _make_env(),
        retry_on_oom=True,
        retry_max_attempts=1,
    )
    assert proc.returncode == 1
    assert proc.retry_count == 0


def test_run_process_loop_no_retry_count_on_normal_exit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        pyfltr.command.process,
        "run_subprocess",
        _make_fake_run_subprocess([0]),
    )
    proc = pyfltr.command.process.run_process_loop(
        ["dummy"],
        _make_env(),
    )
    assert proc.returncode == 0
    assert proc.retry_count == 0


def test_run_process_loop_no_retry_when_timeout_exceeded(monkeypatch: pytest.MonkeyPatch) -> None:

    def fake_timeout(commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any) -> subprocess.CompletedProcess[str]:
        del commandline
        raise pyfltr.command.process.TimeoutExceededExecution(output="", elapsed=2.0, timeout=1.0)

    monkeypatch.setattr(pyfltr.command.process, "run_subprocess", fake_timeout)
    proc = pyfltr.command.process.run_process_loop(
        ["dummy"],
        _make_env(),
        retry_on_oom=True,
        retry_max_attempts=3,
    )
    assert proc.returncode == pyfltr.command.process.TIMEOUT_RETURNCODE
    assert proc.timeout_exceeded is True
    assert proc.retry_count == 0


def test_run_process_loop_oom_then_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    call_count = 0

    def fake_oom_then_timeout(
        commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any
    ) -> subprocess.CompletedProcess[str]:
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return subprocess.CompletedProcess(args=commandline, returncode=137, stdout="")
        raise pyfltr.command.process.TimeoutExceededExecution(output="", elapsed=2.0, timeout=1.0)

    monkeypatch.setattr(pyfltr.command.process, "run_subprocess", fake_oom_then_timeout)
    proc = pyfltr.command.process.run_process_loop(
        ["dummy"],
        _make_env(),
        retry_on_oom=True,
        retry_max_attempts=1,
    )
    assert proc.returncode == pyfltr.command.process.TIMEOUT_RETURNCODE
    assert proc.timeout_exceeded is True
    assert proc.retry_count == 1


def test_timeout_reports_remaining_processes_with_action(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:

    class _RemainingProcess:
        pid = 424242

    def _wait_for_exit(procs: typing.Any, *, timeout: float) -> list[_RemainingProcess]:
        del procs, timeout
        return [_RemainingProcess()]

    monkeypatch.setattr(pyfltr.command.process, "wait_for_exit", _wait_for_exit)
    with caplog.at_level("WARNING", logger="pyfltr.command.process"):
        proc = pyfltr.command.process.run_process_loop(
            [sys.executable, "-c", _SLEEP_BEYOND_TEST_TIMEOUT],
            _make_env(),
            timeout=0.1,
        )
    assert proc.timeout_exceeded is True
    assert "424242" in caplog.text
    assert "Get-Process -Id <PID>" in caplog.text
    assert "kill -KILL <PID>" in caplog.text


def test_run_probe_decodes_both_streams(tmp_path: pathlib.Path) -> None:
    command = [
        sys.executable,
        "-c",
        r"import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()+b'\xff'); sys.stderr.buffer.write(b'\xfe')",
    ]
    result = pyfltr.command.process.run_probe(command, stdin_data="例", cwd=tmp_path, timeout=10)
    assert result.returncode == 0
    assert result.stdout == r"例\xff"
    assert result.stderr == r"\xfe"
    with pytest.raises(UnicodeDecodeError):
        pyfltr.command.process.run_probe(command, stdin_data="", cwd=tmp_path, timeout=10, errors="strict")


@pytest.mark.parametrize("interrupt", [True, False])
def test_probe_stops_descendants(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, *, interrupt: bool) -> None:
    script = """
import pathlib, subprocess, sys
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
pathlib.Path("starting").write_text(str(child.pid))
pathlib.Path("starting").rename("ready")
child.wait()
"""
    release = threading.Event()
    run_timer = threading.Timer.run

    def start_when_ready(timer: threading.Timer) -> None:
        release.wait(timeout=10)
        run_timer(timer)

    monkeypatch.setattr(threading.Timer, "run", start_when_ready)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(
            pyfltr.command.process.run_probe, [sys.executable, "-c", script], cwd=tmp_path, timeout=15 if interrupt else 0.01
        )
        deadline = time.monotonic() + 10
        while True:
            try:
                pid = int((tmp_path / "ready").read_text())
                break
            except OSError:
                assert time.monotonic() < deadline
                time.sleep(0.01)
        try:
            if interrupt:
                pyfltr.command.process.terminate_active_processes()
            release.set()
            with pytest.raises(pyfltr.command.process.InterruptedExecution if interrupt else subprocess.TimeoutExpired):
                future.result(timeout=15)
            assert not _wait_gone([pid], timeout=3)
        finally:
            release.set()
            if not future.done():
                pyfltr.command.process.terminate_active_processes()


@pytest.mark.skipif(os.name != "posix", reason="POSIXの起動中に保留したシグナルを再送する")
def test_interrupt_during_failed_probe_launch(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    def fail_launch(*_args: typing.Any, **_kwargs: typing.Any) -> typing.NoReturn:
        signal.raise_signal(signal.SIGINT)
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "Popen", fail_launch)
    with pytest.raises(KeyboardInterrupt):
        pyfltr.command.process.run_probe([sys.executable], cwd=tmp_path, timeout=10)
