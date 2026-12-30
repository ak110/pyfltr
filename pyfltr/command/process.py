from __future__ import annotations

# psutilは、プロセスツリーの停止で初めて使う時に読み込む。
# Python 3.15以上で遅延importとなり、それ未満のバージョンでは通常のimportとして扱われる（PEP 810）。
__lazy_modules__ = ["psutil"]

import atexit
import contextlib
import contextvars
import os
import pathlib
import shlex
import signal
import subprocess
import tempfile
import threading
import time
import typing

import psutil

import pyfltr.command.core_
import pyfltr.config.model
import pyfltr.executable

logger = __import__("logging").getLogger(__name__)


class ProcessRegistry:
    def __init__(self) -> None:
        self.processes: list[subprocess.Popen[typing.Any]] = []
        self.stopped: set[subprocess.Popen[typing.Any]] = set()
        self.lock = threading.Lock()
        self.terminations = 0

    def add(self, proc: subprocess.Popen[typing.Any], *, before_launch: int) -> bool:
        with self.lock:
            if self.terminations != before_launch:
                return False
            self.processes.append(proc)
            return True

    def remove(self, proc: subprocess.Popen[typing.Any]) -> None:
        with self.lock, contextlib.suppress(ValueError):
            self.stopped.discard(proc)
            self.processes.remove(proc)

    def was_stopped(self, proc: subprocess.Popen[typing.Any]) -> bool:
        with self.lock:
            return proc in self.stopped

    def snapshot(self) -> list[subprocess.Popen[typing.Any]]:
        with self.lock:
            return list(self.processes)

    def terminate_all(self, *, timeout: float) -> None:
        with self.lock:
            self.terminations += 1
        for proc in self.snapshot():
            with self.lock:
                self.stopped.add(proc)
            with contextlib.suppress(OSError):
                _kill_process_tree(proc, timeout=timeout)

    def cleanup(self) -> None:
        self.terminate_all(timeout=1.0)


_DEFAULT_REGISTRY = ProcessRegistry()

active_processes = _DEFAULT_REGISTRY.processes
active_processes_lock = _DEFAULT_REGISTRY.lock


class InterruptedExecution(Exception):
    pass


class TimeoutExceededExecution(Exception):
    def __init__(self, *, output: str, elapsed: float, timeout: float) -> None:
        super().__init__(f"timeout exceeded after {timeout:.1f}s (elapsed={elapsed:.1f}s)")
        self.output = output
        self.elapsed = elapsed
        self.timeout = timeout


def stop_processes(processes: typing.Sequence[psutil.Process], *, timeout: float) -> list[psutil.Process]:
    """終了を要求し、続けて強制終了して、それでも残ったものを返す。 pyfltr: allow-comment

    主スレッドだけが終わり、ほかのスレッドが動き続けるプロセスもゾンビと報告されるため、強制終了は全件へ送る。
    """
    for process in processes:
        with contextlib.suppress(psutil.Error):
            process.terminate()
    wait_for_exit(processes, timeout=timeout)
    for process in processes:
        with contextlib.suppress(psutil.Error):
            process.kill()
    return wait_for_exit(processes, timeout=timeout)


def wait_for_exit(processes: typing.Iterable[psutil.Process], *, timeout: float) -> list[psutil.Process]:
    """プロセスの終了を待ち、時間内に終わらなかったものを返す。 pyfltr: allow-comment

    子の回収は起動元に任せる。起動元の回収と並行してpsutil.wait_procsを呼ぶとpidfd_openが失敗することがある。initのないコンテナでは、
    親を失って終了したプロセスを回収する主体がなくPIDが残るため、ゾンビを終了済みとして扱う。
    """
    deadline = time.monotonic() + timeout
    alive = list(processes)
    while True:
        alive = [process for process in alive if not _has_exited(process)]
        remaining = deadline - time.monotonic()
        if not alive or remaining <= 0:
            return alive
        time.sleep(min(0.05, remaining))


def _has_exited(process: psutil.Process) -> bool:
    try:
        return not process.is_running() or process.status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True
    except psutil.AccessDenied:
        return False


def _kill_process_tree(proc: subprocess.Popen[typing.Any], *, timeout: float) -> None:
    targets: list[psutil.Process] = []
    if os.name == "nt":
        with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
            parent = psutil.Process(proc.pid)
            targets = parent.children(recursive=True)
        with contextlib.suppress(OSError):
            proc.terminate()
        for child in targets:
            with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                child.terminate()
        with contextlib.suppress(psutil.NoSuchProcess):
            targets.append(psutil.Process(proc.pid))
        _, targets = psutil.wait_procs(targets, timeout=timeout)
        for child in targets:
            with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                child.kill()
    else:
        # start_new_session=Trueで起動するため、本体の終了後も起動時のPIDがグループIDになる。 pyfltr: allow-comment
        # os.killpgとsignal.SIGKILLはWindowsの型スタブにない。 pyfltr: allow-comment
        if proc.returncode is not None and psutil.pid_exists(proc.pid):
            return
        # 親が終了すると別グループを作った子孫をたどれなくなるため、先に控える。 pyfltr: allow-comment
        if proc.returncode is None:
            with contextlib.suppress(psutil.NoSuchProcess, psutil.AccessDenied):
                targets = psutil.Process(proc.pid).children(recursive=True)
        try:
            os.killpg(proc.pid, signal.SIGTERM)  # type: ignore[attr-defined,unused-ignore]  # pyright: ignore[reportAttributeAccessIssue]  # ty: ignore  # pylint: disable=no-member
        except ProcessLookupError:
            if not targets:
                return

        deadline = time.monotonic() + timeout
        if targets:
            targets = stop_processes(targets, timeout=timeout)
        with contextlib.suppress(ProcessLookupError, PermissionError):
            while (remaining := deadline - time.monotonic()) > 0:
                proc.poll()
                os.killpg(proc.pid, 0)  # type: ignore[attr-defined,unused-ignore]  # pyright: ignore[reportAttributeAccessIssue]  # ty: ignore  # pylint: disable=no-member
                time.sleep(min(0.05, remaining))
            if proc.poll() is None or not psutil.pid_exists(proc.pid):
                os.killpg(proc.pid, signal.SIGKILL)  # type: ignore[attr-defined,unused-ignore]  # pyright: ignore[reportAttributeAccessIssue]  # ty: ignore  # pylint: disable=no-member
        if proc.poll() is None:
            with contextlib.suppress(psutil.NoSuchProcess):
                targets.append(psutil.Process(proc.pid))

    still_alive = wait_for_exit(targets, timeout=timeout)
    if still_alive:
        remaining_pids = [p.pid for p in still_alive]
        logger.warning(
            "プロセスツリーの停止を試みましたが終了しないプロセスが残っています: pids=%s。"
            "表示したPIDをWindowsでは `Get-Process -Id <PID>`、POSIXでは `ps -p <PID> -o pid,args` で確認し、"
            "この実行のプロセスが残っている場合は `Stop-Process -Id <PID> -Force` または "
            "`kill -KILL <PID>` で停止してください",
            remaining_pids,
        )


atexit.register(_DEFAULT_REGISTRY.cleanup)


def kill_process_tree(proc: subprocess.Popen[typing.Any], *, timeout: float) -> None:
    with defer_interrupts(), contextlib.suppress(OSError):
        _kill_process_tree(proc, timeout=timeout)


@contextlib.contextmanager
def defer_interrupts() -> typing.Generator[None]:
    if os.name != "posix" or threading.current_thread() is not threading.main_thread():
        yield
        return
    pending: list[int] = []
    try:
        with contextlib.ExitStack() as handlers:
            for sig in (signal.SIGINT, signal.SIGTERM):
                previous = signal.getsignal(sig)
                if callable(previous):
                    handlers.callback(signal.signal, sig, previous)
                    signal.signal(sig, lambda number, _: pending.append(number))
            yield
    finally:
        for number in pending:
            signal.raise_signal(number)


_stage_start = contextvars.ContextVar[int | None]("stage_start", default=None)


@contextlib.contextmanager
def interruptible_stage(terminations: int | None) -> typing.Generator[None]:
    token = _stage_start.set(termination_count() if terminations is None else terminations)
    try:
        yield
    finally:
        _stage_start.reset(token)


@contextlib.contextmanager
def tracked_process_tree(
    commandline: list[str], env: dict[str, str], **kwargs: typing.Any
) -> typing.Generator[subprocess.Popen[typing.Any]]:
    before_launch = termination_count()
    stage_start = _stage_start.get()
    if stage_start is not None and stage_start != before_launch:
        raise InterruptedExecution
    arguments = pyfltr.executable.launch_arguments(commandline, env)
    with contextlib.ExitStack() as stack:
        with defer_interrupts():
            proc = stack.enter_context(subprocess.Popen(arguments, env=env, **kwargs))
            stack.enter_context(_registered_process(proc, before_launch))
        yield proc


@contextlib.contextmanager
def _registered_process(proc: subprocess.Popen[typing.Any], before_launch: int) -> typing.Generator[None]:
    try:
        if not _DEFAULT_REGISTRY.add(proc, before_launch=before_launch):
            raise InterruptedExecution
        yield
    except TimeoutExceededExecution:
        raise
    except BaseException:
        kill_process_tree(proc, timeout=5.0)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=5.0)
        raise
    else:
        if _DEFAULT_REGISTRY.was_stopped(proc):
            raise InterruptedExecution
    finally:
        _DEFAULT_REGISTRY.remove(proc)


def terminate_active_processes(*, timeout: float = 5.0) -> None:
    with defer_interrupts():
        _DEFAULT_REGISTRY.terminate_all(timeout=timeout)


def termination_count() -> int:
    """`terminate_active_processes`を呼んだ回数。起動前の待機が停止の要求を検出するために使う。 pyfltr: allow-comment"""
    with _DEFAULT_REGISTRY.lock:
        return _DEFAULT_REGISTRY.terminations


def _on_timeout(proc: subprocess.Popen[str], fired: threading.Event) -> None:
    fired.set()
    with contextlib.suppress(OSError):
        _kill_process_tree(proc, timeout=5.0)


def _process_group_options() -> dict[str, typing.Any]:
    popen_extra: dict[str, typing.Any] = {}
    if os.name == "nt":
        # CREATE_NEW_PROCESS_GROUPはWindows専用の定数。getattrの3引数形式を使うと
        # ruff B009のgetattr→属性アクセス変換対象外になるため、型チェッカー誤検知を回避できる。
        popen_extra["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_extra["start_new_session"] = True
    return popen_extra


@typing.overload
def run_probe(
    commandline: list[str], *, cwd: pathlib.Path | None, timeout: float, stdin_data: bytes
) -> subprocess.CompletedProcess[bytes]: ...


@typing.overload
def run_probe(
    commandline: list[str],
    *,
    cwd: pathlib.Path | None,
    timeout: float,
    stdin_data: str | None = None,
    env: dict[str, str] | None = None,
    errors: str = "backslashreplace",
) -> subprocess.CompletedProcess[str]: ...


def run_probe(
    commandline: list[str],
    *,
    cwd: pathlib.Path | None,
    timeout: float,
    stdin_data: str | bytes | None = None,
    env: dict[str, str] | None = None,
    errors: str = "backslashreplace",
) -> subprocess.CompletedProcess[str] | subprocess.CompletedProcess[bytes]:
    with contextlib.ExitStack() as stack:
        source = None
        if stdin_data is not None:
            source = stack.enter_context(tempfile.TemporaryFile())
            source.write(stdin_data.encode("utf-8", errors) if isinstance(stdin_data, str) else stdin_data)
            source.seek(0)
        out = stack.enter_context(tempfile.TemporaryFile())
        err = stack.enter_context(tempfile.TemporaryFile())
        with tracked_process_tree(
            commandline,
            os.environ.copy() if env is None else env,
            cwd=cwd,
            stdin=source,
            stdout=out,
            stderr=err,
            **_process_group_options(),
        ) as proc:
            fired = threading.Event()
            timer = threading.Timer(timeout, _on_timeout, args=(proc, fired))
            timer.daemon = True
            timer.start()
            try:
                proc.wait()
            finally:
                timer.cancel()
                timer.join()
        out.seek(0)
        err.seek(0)
        stdout = out.read()
        stderr = err.read()
    if fired.is_set():
        raise subprocess.TimeoutExpired(commandline, timeout, output=stdout, stderr=stderr)
    if isinstance(stdin_data, bytes):
        return subprocess.CompletedProcess(commandline, proc.returncode, stdout, stderr)
    return subprocess.CompletedProcess(
        commandline,
        proc.returncode,
        stdout.decode("utf-8", errors),
        stderr.decode("utf-8", "strict" if errors == "strict" else "backslashreplace"),
    )


def run_subprocess(
    commandline: list[str],
    env: dict[str, str],
    on_output: typing.Callable[[str], None] | None = None,
    *,
    is_interrupted: typing.Callable[[], bool] | None = None,
    on_subprocess_start: typing.Callable[[], None] | None = None,
    on_subprocess_end: typing.Callable[[], None] | None = None,
    timeout: float | None = None,
    cwd: pathlib.Path | None = None,
    separate_stderr: bool = False,
) -> subprocess.CompletedProcess[str]:
    if is_interrupted is not None and is_interrupted():
        raise InterruptedExecution
    timeout_active = timeout is not None and timeout > 0
    timeout_fired = threading.Event()
    timer: threading.Timer | None = None
    start_monotonic = time.monotonic()
    try:
        with contextlib.ExitStack() as stack:
            # 親が先に終了しても子孫が継承したパイプのEOFを待たずに解決結果を回収する。 pyfltr: allow-comment
            out = stack.enter_context(tempfile.TemporaryFile()) if separate_stderr else None
            err = stack.enter_context(tempfile.TemporaryFile()) if separate_stderr else None
            proc = stack.enter_context(
                tracked_process_tree(
                    commandline,
                    env,
                    stdout=out if out is not None else subprocess.PIPE,
                    stderr=err if err is not None else subprocess.STDOUT,
                    text=True,
                    encoding="utf-8",
                    errors="backslashreplace",
                    cwd=str(cwd) if cwd is not None else None,
                    **_process_group_options(),
                )
            )
            subprocess_started = False

            try:
                if on_subprocess_start is not None:
                    on_subprocess_start()
                subprocess_started = True
                if is_interrupted is not None and is_interrupted():
                    raise InterruptedExecution

                if timeout_active:
                    assert timeout is not None
                    timer = threading.Timer(timeout, _on_timeout, args=(proc, timeout_fired))
                    timer.daemon = True
                    timer.start()

                stderr = None
                if out is not None and err is not None:
                    proc.wait()
                    out.seek(0)
                    err.seek(0)
                    stdout = out.read().decode("utf-8", errors="backslashreplace")
                    stderr = err.read().decode("utf-8", errors="backslashreplace")
                else:
                    output_lines: list[str] = []
                    assert proc.stdout is not None
                    for line in proc.stdout:
                        if is_interrupted is not None and is_interrupted():
                            raise InterruptedExecution
                        output_lines.append(line)
                        if on_output is not None:
                            on_output(line)
                    proc.wait()
                    stdout = "".join(output_lines)
                if timeout_fired.is_set():
                    assert timeout is not None
                    assert timer is not None
                    timer.join()
                    raise TimeoutExceededExecution(
                        output=stdout,
                        elapsed=time.monotonic() - start_monotonic,
                        timeout=timeout,
                    )
                return subprocess.CompletedProcess(
                    args=commandline,
                    returncode=proc.returncode,
                    stdout=stdout,
                    stderr=stderr,
                )
            finally:
                if timer is not None:
                    timer.cancel()
                if subprocess_started and on_subprocess_end is not None:
                    on_subprocess_end()
    except FileNotFoundError as e:
        message = (
            f"実行ファイルが見つかりません: {commandline[0]} ({e})。PATHと対象ツールの `<command>-path` 設定を確認し、"
            "実行ファイルを導入するか存在するパスを指定してください。\n"
        )
        if on_output is not None:
            on_output(message)
        return subprocess.CompletedProcess(
            args=commandline,
            returncode=127,
            stdout="" if separate_stderr else message,
            stderr=message if separate_stderr else None,
        )


# POSIX慣習でタイムアウト停止に使われる124を踏襲し、シェル経由のtimeout(1)等と整合させる。
TIMEOUT_RETURNCODE: int = 124

OOM_RETURNCODES: frozenset[int] = frozenset({-9, 137})


def is_oom_returncode(returncode: int | None) -> bool:
    return returncode in OOM_RETURNCODES


class CompletedProcessWithTimeoutInfo(subprocess.CompletedProcess[str]):
    timeout_exceeded: bool
    retry_count: int

    def __init__(
        self,
        *,
        args: list[str] | tuple[str, ...],
        returncode: int,
        stdout: str,
        timeout_exceeded: bool = False,
        retry_count: int = 0,
    ) -> None:
        super().__init__(args=args, returncode=returncode, stdout=stdout)
        self.timeout_exceeded = timeout_exceeded
        self.retry_count = retry_count


def run_process_loop(
    commandline: list[str],
    env: dict[str, str],
    on_output: typing.Callable[[str], None] | None = None,
    *,
    is_interrupted: typing.Callable[[], bool] | None = None,
    on_subprocess_start: typing.Callable[[], None] | None = None,
    on_subprocess_end: typing.Callable[[], None] | None = None,
    timeout: float | None = None,
    cwd: pathlib.Path | None = None,
    retry_on_oom: bool = False,
    retry_max_attempts: int = 0,
    verbose: bool = False,
) -> CompletedProcessWithTimeoutInfo:
    if verbose and on_output is not None:
        on_output(f"commandline: {shlex.join(commandline)}\n")
    attempt = 0
    while True:
        try:
            proc = run_subprocess(
                commandline,
                env,
                on_output,
                is_interrupted=is_interrupted,
                on_subprocess_start=on_subprocess_start,
                on_subprocess_end=on_subprocess_end,
                timeout=timeout,
                cwd=cwd,
            )
        except TimeoutExceededExecution as e:
            message = (
                f"\nTimeout exceeded after {e.timeout:.1f}s (elapsed={e.elapsed:.1f}s)."
                " If the tool legitimately needs more time, raise `command-timeout`"
                " or the per-tool `<command>-timeout` in [tool.pyfltr].\n"
            )
            if on_output is not None:
                on_output(message)
            combined_output = e.output + message
            return CompletedProcessWithTimeoutInfo(
                args=commandline,
                returncode=TIMEOUT_RETURNCODE,
                stdout=combined_output,
                timeout_exceeded=True,
                retry_count=attempt,
            )
        if retry_on_oom and attempt < retry_max_attempts and is_oom_returncode(proc.returncode):
            attempt += 1
            logger.warning(
                "OOM検知のためリトライする。returncode=%s、試行 %d/%d。自動再試行中は対応不要です。"
                "最終的に失敗した場合はメモリーの空きを確保するか jobs を減らして再実行してください。",
                proc.returncode,
                attempt,
                retry_max_attempts,
            )
            continue
        return CompletedProcessWithTimeoutInfo(
            args=commandline,
            returncode=proc.returncode,
            stdout=proc.stdout,
            timeout_exceeded=False,
            retry_count=attempt,
        )


def run_process(
    request: pyfltr.command.core_.ExecutionRequest,
    commandline: list[str] | None = None,
) -> CompletedProcessWithTimeoutInfo:
    return run_process_loop(
        request.params.commandline if commandline is None else commandline,
        request.env,
        request.ctx.on_output,
        verbose=request.verbose,
        is_interrupted=request.ctx.is_interrupted,
        on_subprocess_start=request.ctx.on_subprocess_start,
        on_subprocess_end=request.ctx.on_subprocess_end,
        timeout=request.timeout,
        cwd=request.cwd,
        **request.retry_options,
    )
