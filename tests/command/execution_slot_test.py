import collections.abc
import contextlib
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
import typing

import pytest

import pyfltr.command.execution_slot

_HOLDER_SCRIPT = """import os
import pathlib
import sys

import pyfltr.command.execution_slot

lock_dir = pathlib.Path(sys.argv[1])
with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, label="holder", should_abort=lambda: True):
    print("held", os.getpid(), flush=True)
    sys.stdin.read()
"""

_CHILD_SCRIPT = """import pathlib
import sys

import pyfltr.command.execution_slot

# 祖先が保持中なら待たずに区間へ入る。継承できなければ待機に入り、中断判定でWaitAbortedになる。
try:
    with pyfltr.command.execution_slot.hold(
        lock_dir=pathlib.Path(sys.argv[1]), should_abort=lambda: True, priority="priority" in sys.argv[2:]
    ):
        print("entered", flush=True)
except pyfltr.command.execution_slot.WaitAborted:
    sys.exit(73)
"""


@pytest.fixture(name="lock_dir")
def _lock_dir(tmp_path: pathlib.Path) -> pathlib.Path:
    return tmp_path / "locks"


@pytest.fixture(autouse=True)
def _single_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "1")


@contextlib.contextmanager
def _holder(tmp_path: pathlib.Path, lock_dir: pathlib.Path) -> collections.abc.Generator[int, None, None]:
    script = tmp_path / "holder.py"
    script.write_text(_HOLDER_SCRIPT, encoding="utf-8")
    with subprocess.Popen(
        [sys.executable, str(script), str(lock_dir)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as process:
        assert process.stdout is not None
        try:
            status, pid = process.stdout.readline().split()
            assert status == "held"
            yield int(pid)
        finally:
            try:
                process.communicate(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate(timeout=30)
                raise
    assert process.returncode == 0


@pytest.mark.parametrize("priority", [False, True])
def test_same_thread_reenters(lock_dir: pathlib.Path, priority: bool) -> None:
    with (
        pyfltr.command.execution_slot.hold(lock_dir=lock_dir),
        pyfltr.command.execution_slot.hold(lock_dir=lock_dir, should_abort=lambda: True, priority=priority),
    ):
        entered = True
    assert entered


@pytest.mark.parametrize("priority", [False, True])
def test_other_thread_waits_until_release(lock_dir: pathlib.Path, priority: bool) -> None:
    events: list[str] = []
    waiting = threading.Event()

    def _other() -> None:
        def _on_wait(owner: pyfltr.command.execution_slot.SlotOwner | None) -> None:
            assert owner is not None
            assert owner.pid == os.getpid()
            events.append("wait")
            waiting.set()

        with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, on_wait=_on_wait, priority=priority):
            events.append("other-entered")

    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        thread = threading.Thread(target=_other)
        thread.start()
        assert waiting.wait(timeout=30)
        events.append("released")
    thread.join(timeout=30)
    assert events == ["wait", "released", "other-entered"]


@pytest.mark.parametrize("priority_args", [[], ["priority"]], ids=["normal", "priority"])
def test_child_process_inherits_owner(tmp_path: pathlib.Path, lock_dir: pathlib.Path, priority_args: list[str]) -> None:
    script = tmp_path / "child.py"
    script.write_text(_CHILD_SCRIPT, encoding="utf-8")
    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
        completed = subprocess.run(
            [sys.executable, str(script), str(lock_dir), *priority_args],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
            check=False,
        )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "entered"


@pytest.mark.skipif(sys.platform != "linux", reason="Linuxの壁時計補正と/procの同一性照合")
@pytest.mark.parametrize("clock_shift", [-9, 9])
def test_clock_correction_preserves_liveness_and_inheritance(
    tmp_path: pathlib.Path, lock_dir: pathlib.Path, clock_shift: int
) -> None:
    script = tmp_path / "child.py"
    script.write_text(_CHILD_SCRIPT, encoding="utf-8")
    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        path = lock_dir / "execution.owner.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["create_time"] += clock_shift
        path.write_text(json.dumps(record), encoding="utf-8")
        owner = pyfltr.command.execution_slot.read_owner(lock_dir)
        assert owner is not None and owner.is_alive()
        completed = subprocess.run(
            [sys.executable, str(script), str(lock_dir)],
            capture_output=True,
            encoding="utf-8",
            errors="backslashreplace",
            timeout=30,
            check=False,
        )
        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.strip() == "entered"
        assert pyfltr.command.execution_slot.read_owner(lock_dir) == owner


@pytest.mark.skipif(sys.platform != "linux", reason="Linuxのboot_idとstarttimeの照合")
@pytest.mark.parametrize("changed", ["boot_id", "linux_start_time"])
def test_reused_pid_does_not_inherit_slot(tmp_path: pathlib.Path, lock_dir: pathlib.Path, changed: str) -> None:
    script = tmp_path / "child.py"
    script.write_text(_CHILD_SCRIPT, encoding="utf-8")
    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        path = lock_dir / "execution.owner.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        if changed == "boot_id":
            record["boot_id"] = "previous-boot"
        else:
            record["linux_start_time"] += 1
        path.write_text(json.dumps(record), encoding="utf-8")
        owner = pyfltr.command.execution_slot.read_owner(lock_dir)
        assert owner is not None and not owner.is_alive()
        completed = subprocess.run(
            [sys.executable, str(script), str(lock_dir)],
            capture_output=True,
            encoding="utf-8",
            errors="backslashreplace",
            timeout=30,
            check=False,
        )
        assert completed.returncode == 73, completed.stderr
        assert "entered" not in completed.stdout


@pytest.mark.skipif(sys.platform != "linux", reason="Linuxの/procによる祖先列挙")
def test_clock_correction_during_parent_lookup_inherits_without_taking_second_slot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, lock_dir: pathlib.Path
) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "2")
    clock_correction = """import os
import psutil

def corrected_create_time(self):
    return 100.0 if self.pid == os.getpid() else 109.0

psutil.Process.create_time = corrected_create_time
"""
    script = tmp_path / "clock_corrected_child.py"
    script.write_text(clock_correction + _RECORDING_CHILD_SCRIPT, encoding="utf-8")
    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        completed = subprocess.run(
            [sys.executable, str(script), str(lock_dir)],
            capture_output=True,
            encoding="utf-8",
            errors="backslashreplace",
            timeout=30,
            check=False,
        )
    assert completed.returncode == 0, completed.stderr
    records = [json.loads(line) for line in completed.stdout.splitlines()]
    finished = [record for record in records if record.get("finished_at") is not None]
    assert len(finished) == 1
    assert finished[0]["outcome"] == "inherited"
    assert records[-1] == {"entered": True}


@pytest.mark.parametrize("priority", [False, True])
def test_unrelated_process_waits_and_abort_does_not_acquire(
    tmp_path: pathlib.Path, lock_dir: pathlib.Path, priority: bool
) -> None:
    with _holder(tmp_path, lock_dir) as holder_pid:
        owners: list[pyfltr.command.execution_slot.SlotOwner | None] = []
        with (
            pytest.raises(pyfltr.command.execution_slot.WaitAborted),
            pyfltr.command.execution_slot.hold(
                lock_dir=lock_dir, should_abort=lambda: bool(owners), on_wait=owners.append, priority=priority
            ),
        ):
            pytest.fail("保持者がいる間は区間へ入らない")
        assert len(owners) == 1
        assert owners[0] is not None
        assert owners[0].pid == holder_pid
        assert owners[0].label == "holder"
        current = pyfltr.command.execution_slot.read_owner(lock_dir)
        assert current is not None
        assert current.pid == holder_pid
        assert pyfltr.command.execution_slot.waiter_count(lock_dir) == 0
    assert pyfltr.command.execution_slot.read_owner(lock_dir) is None
    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, should_abort=lambda: True):
        pass


def test_priority_owner_write_failure_releases_request_and_slot(
    monkeypatch: pytest.MonkeyPatch, lock_dir: pathlib.Path
) -> None:
    def fail_write(_owner_path: pathlib.Path, _label: str | None) -> typing.NoReturn:
        raise OSError("owner write failed")

    with monkeypatch.context() as patch:
        patch.setattr(pyfltr.command.execution_slot, "_write_owner", fail_write)
        with (
            pytest.raises(OSError, match="owner write failed"),
            pyfltr.command.execution_slot.hold(lock_dir=lock_dir, priority=True),
        ):
            pytest.fail("保持者記録に失敗した実行は枠を使わない")
    assert pyfltr.command.execution_slot.waiter_count(lock_dir) == 0
    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, should_abort=lambda: True):
        pass


@pytest.mark.skipif(sys.platform != "linux", reason="Linuxの/procによる祖先列挙")
def test_reused_intermediate_pid_does_not_inherit_unrelated_owner(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, lock_dir: pathlib.Path
) -> None:
    with _holder(tmp_path, lock_dir) as holder_pid:
        owner = pyfltr.command.execution_slot.read_owner(lock_dir)
        assert owner is not None and owner.linux_start_time is not None
        sample = pathlib.Path(f"/proc/{os.getpid()}/stat").read_text(encoding="utf-8")

        def _stat(pid: int, ppid: int, start: int) -> str:
            fields = sample.rsplit(")", 1)[1].split()
            fields[1], fields[19] = str(ppid), str(start)
            return f"{pid} (race-test) " + " ".join(fields)

        middle_pid = max(os.getpid(), holder_pid) + 1_000_000_000
        current_path = pathlib.Path(f"/proc/{os.getpid()}/stat")
        middle_path = pathlib.Path(f"/proc/{middle_pid}/stat")
        child_stat = _stat(os.getpid(), middle_pid, owner.linux_start_time + 3)
        old_parent = _stat(middle_pid, 0, owner.linux_start_time + 1)
        reused_parent = _stat(middle_pid, holder_pid, owner.linux_start_time + 2)
        parent_observed = False
        reused = False

        def _read_proc(path: pathlib.Path, encoding: str | None = None, errors: str | None = None, **kwargs: typing.Any) -> str:
            nonlocal parent_observed, reused
            if path == middle_path:
                parent_observed = True
                return reused_parent if reused else old_parent
            if path == current_path:
                if parent_observed:
                    reused = True
                return child_stat
            with path.open(encoding=encoding, errors=errors, **kwargs) as file:
                return file.read()

        monkeypatch.setattr(pathlib.Path, "read_text", _read_proc)
        with (
            pytest.raises(pyfltr.command.execution_slot.WaitAborted),
            pyfltr.command.execution_slot.hold(lock_dir=lock_dir, should_abort=lambda: True),
        ):
            pytest.fail("祖先でない保持者を継承して区間へ入らない")


def test_release_after_exception(lock_dir: pathlib.Path) -> None:
    with pytest.raises(RuntimeError), pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        raise RuntimeError("boom")
    entered: list[bool] = []

    def _other() -> None:
        with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, should_abort=lambda: True):
            entered.append(True)

    thread = threading.Thread(target=_other)
    thread.start()
    thread.join(timeout=30)
    assert entered == [True]


def _intervals(
    events: list[pyfltr.command.execution_slot.SlotWait],
) -> dict[tuple[str, int], list[pyfltr.command.execution_slot.SlotWait]]:
    grouped: dict[tuple[str, int], list[pyfltr.command.execution_slot.SlotWait]] = {}
    for event in events:
        grouped.setdefault((event.kind, event.sequence), []).append(event)
    return grouped


def _assert_pair(pair: list[pyfltr.command.execution_slot.SlotWait], outcome: str) -> pyfltr.command.execution_slot.SlotWait:
    started, finished = pair
    assert (started.finished_at, started.elapsed, started.outcome) == (None, None, None)
    assert finished.started_at == started.started_at
    assert finished.finished_at is not None
    assert finished.elapsed is not None
    assert finished.elapsed >= 0
    assert finished.outcome == outcome
    return finished


def test_wait_interval_without_contention(lock_dir: pathlib.Path) -> None:
    events: list[pyfltr.command.execution_slot.SlotWait] = []
    nested: list[pyfltr.command.execution_slot.SlotWait] = []
    with (
        pyfltr.command.execution_slot.hold(lock_dir=lock_dir, on_wait_interval=events.append),
        pyfltr.command.execution_slot.hold(lock_dir=lock_dir, on_wait_interval=nested.append),
    ):
        pass
    grouped = _intervals(events)
    assert list(grouped) == [("initial", 0)]
    finished = _assert_pair(grouped["initial", 0], "acquired")
    assert finished.elapsed is not None
    assert finished.elapsed < 1
    assert finished.to_dict()["kind"] == "initial"
    assert not nested


def test_wait_interval_measures_initial_wait(tmp_path: pathlib.Path, lock_dir: pathlib.Path) -> None:
    events: list[pyfltr.command.execution_slot.SlotWait] = []
    waiting = threading.Event()

    def _on_wait(owner: pyfltr.command.execution_slot.SlotOwner | None) -> None:
        del owner
        waiting.set()

    def _other() -> None:
        with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, on_wait=_on_wait, on_wait_interval=events.append):
            pass

    thread = threading.Thread(target=_other)
    with _holder(tmp_path, lock_dir):
        thread.start()
        assert waiting.wait(30)
        time.sleep(0.5)
    thread.join(timeout=30)
    finished = _assert_pair(_intervals(events)["initial", 0], "acquired")
    assert finished.elapsed is not None
    assert finished.elapsed >= 0.5


def test_wait_interval_reports_abort_and_interrupt(lock_dir: pathlib.Path) -> None:
    aborted: list[pyfltr.command.execution_slot.SlotWait] = []
    interrupted: list[pyfltr.command.execution_slot.SlotWait] = []
    raised: list[str] = []

    def _raise_interrupt() -> bool:
        raise KeyboardInterrupt

    def _other() -> None:
        for should_abort, events in ((lambda: True, aborted), (_raise_interrupt, interrupted)):
            try:
                with pyfltr.command.execution_slot.hold(
                    lock_dir=lock_dir, should_abort=should_abort, on_wait_interval=events.append
                ):
                    raised.append("entered")
            except (pyfltr.command.execution_slot.WaitAborted, KeyboardInterrupt) as e:
                raised.append(type(e).__name__)

    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        thread = threading.Thread(target=_other)
        thread.start()
        thread.join(30)
        assert not thread.is_alive()
    assert raised == ["WaitAborted", "KeyboardInterrupt"]
    _assert_pair(_intervals(aborted)["initial", 0], "aborted")
    _assert_pair(_intervals(interrupted)["initial", 0], "interrupted")


_RECORDING_CHILD_SCRIPT = """import json
import pathlib
import sys

import pyfltr.command.execution_slot


def _record(wait):
    print(json.dumps(wait.to_dict()), flush=True)


with pyfltr.command.execution_slot.hold(lock_dir=pathlib.Path(sys.argv[1]), on_wait_interval=_record):
    print(json.dumps({"entered": True}), flush=True)
"""


def test_wait_interval_inherited_child(tmp_path: pathlib.Path, lock_dir: pathlib.Path) -> None:
    script = tmp_path / "recording_child.py"
    script.write_text(_RECORDING_CHILD_SCRIPT, encoding="utf-8")
    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        completed = subprocess.run(
            [sys.executable, str(script), str(lock_dir)], capture_output=True, text=True, timeout=60, check=False
        )
    assert completed.returncode == 0, completed.stderr
    records = [json.loads(line) for line in completed.stdout.splitlines()]
    assert [record.get("outcome") for record in records] == [None, "inherited", None]
    assert {(record["kind"], record["sequence"]) for record in records[:2]} == {("initial", 0)}
    assert records[-1] == {"entered": True}


def _kill_if_running(process: subprocess.Popen[str]) -> None:
    if process.poll() is None:
        process.kill()


def test_wait_interval_external_caller(tmp_path: pathlib.Path, lock_dir: pathlib.Path) -> None:
    script = tmp_path / "recording_child.py"
    script.write_text(_RECORDING_CHILD_SCRIPT, encoding="utf-8")
    with contextlib.ExitStack() as stack:
        holder = stack.enter_context(contextlib.ExitStack())
        holder.enter_context(_holder(tmp_path, lock_dir))
        process = stack.enter_context(
            subprocess.Popen([sys.executable, str(script), str(lock_dir)], stdout=subprocess.PIPE, text=True)
        )
        stack.callback(_kill_if_running, process)
        assert process.stdout is not None
        started = json.loads(process.stdout.readline())
        assert started["finished_at"] is None
        time.sleep(0.5)
        holder.close()
        remaining = process.stdout.read()
        assert process.wait(timeout=60) == 0
    finished, entered = [json.loads(line) for line in remaining.splitlines()]
    assert finished["outcome"] == "acquired"
    assert finished["started_at"] == started["started_at"]
    assert finished["elapsed"] >= 0.5
    assert entered == {"entered": True}


class _RecordFailure(Exception):
    pass


def test_wait_interval_elapsed_starts_before_start_callback(lock_dir: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    now = [100.0]
    monkeypatch.setattr(pyfltr.command.execution_slot.time, "monotonic", lambda: now[0])
    events: list[pyfltr.command.execution_slot.SlotWait] = []

    def _record(wait: pyfltr.command.execution_slot.SlotWait) -> None:
        events.append(wait)
        if wait.finished_at is None:
            now[0] += 0.25

    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, on_wait_interval=_record):
        pass
    finished = _assert_pair(_intervals(events)["initial", 0], "acquired")
    assert finished.elapsed == 0.25


def test_wait_interval_callback_failure_releases_slot(lock_dir: pathlib.Path) -> None:

    def _record(wait: pyfltr.command.execution_slot.SlotWait) -> None:
        if wait.finished_at is not None:
            raise _RecordFailure

    with pytest.raises(_RecordFailure), pyfltr.command.execution_slot.hold(lock_dir=lock_dir, on_wait_interval=_record):
        pytest.fail("記録に失敗した取得は区間へ入らない")
    assert pyfltr.command.execution_slot.read_owner(lock_dir) is None
    acquired: list[bool] = []

    def _other() -> None:
        with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, should_abort=lambda: True):
            acquired.append(True)

    other = threading.Thread(target=_other)
    other.start()
    other.join(30)
    assert acquired == [True]


@pytest.mark.parametrize(("raw", "expected"), [(None, 2), ("", 2), ("1", 1), ("2", 2)])
def test_slot_count_accepts_lowering_only(monkeypatch: pytest.MonkeyPatch, raw: str | None, expected: int) -> None:
    if raw is None:
        monkeypatch.delenv(pyfltr.command.execution_slot.SLOTS_ENV)
    else:
        monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, raw)
    assert pyfltr.command.execution_slot.slot_count() == expected


@pytest.mark.parametrize("raw", ["0", "3", "-1", "two"])
def test_slot_count_rejects_out_of_range(monkeypatch: pytest.MonkeyPatch, lock_dir: pathlib.Path, raw: str) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, raw)
    with (
        pytest.raises(ValueError, match=pyfltr.command.execution_slot.SLOTS_ENV),
        pyfltr.command.execution_slot.hold(lock_dir=lock_dir),
    ):
        pytest.fail("不正な指定では区間へ入らない")


@pytest.mark.timeout(120)
def test_two_slots_let_second_process_enter_and_third_wait(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, lock_dir: pathlib.Path
) -> None:
    monkeypatch.delenv(pyfltr.command.execution_slot.SLOTS_ENV)
    with _holder(tmp_path, lock_dir) as first_pid:
        with _holder(tmp_path, lock_dir) as second_pid:
            owners = pyfltr.command.execution_slot.read_owners(lock_dir)
            assert sorted(owner.pid for owner in owners) == sorted([first_pid, second_pid])
            notified: list[pyfltr.command.execution_slot.SlotOwner | None] = []
            with (
                pytest.raises(pyfltr.command.execution_slot.WaitAborted),
                pyfltr.command.execution_slot.hold(
                    lock_dir=lock_dir, should_abort=lambda: bool(notified), on_wait=notified.append
                ),
            ):
                pytest.fail("2つの枠が埋まっている間は3件目は区間へ入らない")
            assert len(notified) == 1
        with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, should_abort=lambda: True):
            pids = [owner.pid for owner in pyfltr.command.execution_slot.read_owners(lock_dir)]
            assert sorted(pids) == sorted([first_pid, os.getpid()])
    assert not pyfltr.command.execution_slot.read_owners(lock_dir)


@pytest.mark.timeout(120)
def test_child_inherits_owner_of_second_slot(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, lock_dir: pathlib.Path
) -> None:
    monkeypatch.delenv(pyfltr.command.execution_slot.SLOTS_ENV)
    script = tmp_path / "child.py"
    script.write_text(_CHILD_SCRIPT, encoding="utf-8")
    with _holder(tmp_path, lock_dir), pyfltr.command.execution_slot.hold(lock_dir=lock_dir):
        completed = subprocess.run(
            [sys.executable, str(script), str(lock_dir)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "entered"


@pytest.mark.parametrize("kind", ["dotdot", "relative", "symlink", "symlink-dotdot"])
def test_hold_accepts_non_canonical_lock_dir(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    (tmp_path / "sub").mkdir()
    other_sub = tmp_path / "other" / "sub"
    other_sub.mkdir(parents=True)
    (tmp_path / "link").symlink_to(other_sub, target_is_directory=True)
    lexical_locks = tmp_path / "cache" / "locks"
    lexical_locks.mkdir(parents=True)

    if kind == "dotdot":
        lock_dir = tmp_path / "sub" / ".." / "cache" / "locks"
        expected_resolved = lexical_locks.resolve()
    elif kind == "relative":
        monkeypatch.chdir(tmp_path)
        lock_dir = pathlib.Path("cache") / "locks"
        expected_resolved = lexical_locks.resolve()
    elif kind == "symlink":
        lock_dir = tmp_path / "link" / "cache" / "locks"
        expected_resolved = (other_sub / "cache" / "locks").resolve()
    else:
        lock_dir = tmp_path / "link" / ".." / "cache" / "locks"
        expected_resolved = (
            lexical_locks.resolve() if sys.platform == "win32" else (tmp_path / "other" / "cache" / "locks").resolve()
        )

    with pyfltr.command.execution_slot.hold(lock_dir=lock_dir, should_abort=lambda: True):
        owner = pyfltr.command.execution_slot.read_owner(lock_dir)
        assert owner is not None
        assert owner.pid == os.getpid()
        assert pyfltr.command.execution_slot.read_owner(expected_resolved) == owner
        assert (expected_resolved / "execution.owner.json").is_file()
        if kind == "symlink-dotdot" and sys.platform != "win32":
            assert not (lexical_locks / "execution.owner.json").exists()
    assert pyfltr.command.execution_slot.read_owner(expected_resolved) is None
    assert pyfltr.command.execution_slot.waiter_count(lock_dir) == 0


def test_hold_coordinates_same_resolved_lock_dir_across_spellings(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other_sub = tmp_path / "other" / "sub"
    other_sub.mkdir(parents=True)
    (tmp_path / "link").symlink_to(other_sub, target_is_directory=True)
    (tmp_path / "cache" / "locks").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)

    if sys.platform == "win32":
        (other_sub / "nested").mkdir()
        canonical = other_sub / "cache" / "locks"
        symlink_alias = tmp_path / "link" / "cache" / "locks"
        dotdot = other_sub / "nested" / ".." / "cache" / "locks"
        relative = pathlib.Path("other") / "sub" / "cache" / "locks"
    else:
        canonical = tmp_path / "other" / "cache" / "locks"
        symlink_alias = tmp_path / "link" / ".." / "cache" / "locks"
        dotdot = tmp_path / "other" / "sub" / ".." / "cache" / "locks"
        relative = pathlib.Path("other") / "cache" / "locks"

    with _holder(tmp_path, symlink_alias) as holder_pid:
        for alias in (canonical, dotdot, relative):
            owner = pyfltr.command.execution_slot.read_owner(alias)
            assert owner is not None
            assert owner.pid == holder_pid
            with (
                pytest.raises(pyfltr.command.execution_slot.WaitAborted),
                pyfltr.command.execution_slot.hold(lock_dir=alias, should_abort=lambda: True),
            ):
                pytest.fail(f"同じ解決先を指す別表記でも解放まで待機する: {alias}")
    with pyfltr.command.execution_slot.hold(lock_dir=canonical, should_abort=lambda: True):
        pass
