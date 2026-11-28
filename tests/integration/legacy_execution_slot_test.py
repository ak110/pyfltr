import contextlib
import functools
import json
import pathlib
import subprocess
import sys
import time

import pytest

import pyfltr.command.execution_slot
from tests.integration import concurrent_runs_helper as helper

_LEGACY_COMMIT = "60855c2a81737bac9fd717781b8b98c01d29f6f2"
_PRE_PRIORITY_COMMIT = "4b566edcfad9a5e17dd46300501577fbaf37f9b8"
_WORKER = """import json
import os
import pathlib
import sys
import time

role, package, directory = sys.argv[1:]
# packageに旧版の実体を渡した場合は旧版、"-"なら現行版を読み込む。
if package != "-":
    sys.path.insert(0, package)

import pyfltr.command.execution_slot as slot
import pyfltr.file_lock

root = pathlib.Path(directory)
priority = {"priority": True} if role.startswith("priority") else {}
with slot.hold(lock_dir=root / "locks", on_wait=lambda _: (root / (role + "-waiting")).touch(), **priority):
    if role.endswith("-gated"):
        # Windowsの仮想環境ではPopenが返すランチャーのPIDとここで保持するPIDが異なる。
        (root / (role + "-pid")).write_text(str(os.getpid()), encoding="utf-8")
    (root / (role + "-entered")).touch()
    # oldとholdは標準入力が閉じられるまで枠を保持し続ける。
    if role in ("old", "hold"):
        sys.stdin.buffer.read()
    if role.endswith("-gated"):
        deadline = time.monotonic() + 60
        while not (root / (role + "-release")).exists():
            if time.monotonic() >= deadline:
                raise TimeoutError(role)
            time.sleep(0.02)
    print(json.dumps({"slot": slot.__file__, "lock": pyfltr.file_lock.__file__, "role": role}), flush=True)
"""


def _prepare_legacy(tmp_path: pathlib.Path, repository: pathlib.Path, commit: str = _LEGACY_COMMIT) -> pathlib.Path:
    legacy = tmp_path / "legacy"
    package = legacy / "pyfltr"
    (package / "command").mkdir(parents=True)
    (package / "__init__.py").touch()
    (package / "command" / "__init__.py").touch()
    sources = ["file_lock.py", "user_cache.py", "command/execution_slot.py"]
    if commit == _PRE_PRIORITY_COMMIT:
        sources.append("timestamps.py")
    for relative in sources:
        source = subprocess.run(
            ["git", "show", f"{commit}:pyfltr/{relative}"],
            cwd=repository,
            check=True,
            capture_output=True,
            timeout=10,
        )
        (package / relative).write_bytes(source.stdout)
    return legacy


@pytest.mark.parametrize("slots", ["1", "2"])
def test_legacy_holder_excludes_current_process_until_release(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, slots: str
) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, slots)
    repository = pathlib.Path(__file__).resolve().parents[2]
    legacy = _prepare_legacy(tmp_path, repository)
    package = legacy / "pyfltr"
    worker = tmp_path / "worker.py"
    worker.write_text(_WORKER, encoding="utf-8")
    argv = [sys.executable, "-I", str(worker)]
    with subprocess.Popen(
        [*argv, "old", str(legacy), str(tmp_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as old:
        try:
            _wait_for(tmp_path / "old-entered", old)
            if sys.platform == "linux":
                owner_path = tmp_path / "locks" / "execution.owner.json"
                record = json.loads(owner_path.read_text(encoding="utf-8"))
                record["create_time"] += 9
                owner_path.write_text(json.dumps(record), encoding="utf-8")
                owner = pyfltr.command.execution_slot.read_owner(tmp_path / "locks")
                assert owner is not None and owner.is_alive()
            with subprocess.Popen(
                [*argv, "new", "-", str(tmp_path)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as current:
                try:
                    if slots == "1":
                        _wait_for(tmp_path / "new-waiting", current)
                        assert not (tmp_path / "new-entered").exists()
                    else:
                        current.wait(timeout=30)
                        assert not (tmp_path / "new-waiting").exists()
                    assert old.poll() is None
                finally:
                    old_output, old_error = old.communicate(timeout=10)
                    current_output, current_error = current.communicate(timeout=10)
        finally:
            old.communicate(timeout=10)
    assert old.returncode == 0, old_error
    assert current.returncode == 0, current_error
    assert (tmp_path / "new-entered").exists()
    old_modules = json.loads(old_output)
    current_modules = json.loads(current_output)
    assert pathlib.Path(old_modules["slot"]).resolve() == package / "command" / "execution_slot.py"
    assert pathlib.Path(old_modules["lock"]).resolve() == package / "file_lock.py"
    assert pathlib.Path(current_modules["slot"]).resolve() == repository / "pyfltr" / "command" / "execution_slot.py"
    assert pathlib.Path(current_modules["lock"]).resolve() == repository / "pyfltr" / "file_lock.py"


def test_legacy_and_current_holders_keep_two_concurrent_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    monkeypatch.delenv(pyfltr.command.execution_slot.SLOTS_ENV, raising=False)
    repository = pathlib.Path(__file__).resolve().parents[2]
    legacy = _prepare_legacy(tmp_path, repository)
    worker = tmp_path / "worker.py"
    worker.write_text(_WORKER, encoding="utf-8")
    argv = [sys.executable, "-I", str(worker)]
    with subprocess.Popen(
        [*argv, "old", str(legacy), str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as old:
        try:
            _wait_for(tmp_path / "old-entered", old)
            with subprocess.Popen(
                [*argv, "hold", "-", str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            ) as holder:
                try:
                    _wait_for(tmp_path / "hold-entered", holder)
                    assert not (tmp_path / "hold-waiting").exists()
                    with subprocess.Popen(
                        [*argv, "new", "-", str(tmp_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE
                    ) as third:
                        try:
                            _wait_for(tmp_path / "new-waiting", third)
                            assert not (tmp_path / "new-entered").exists()
                            _, holder_error = holder.communicate(timeout=10)
                            third.wait(timeout=30)
                            assert (tmp_path / "new-entered").exists()
                            assert old.poll() is None
                        finally:
                            _, third_error = third.communicate(timeout=10)
                finally:
                    holder.communicate(timeout=10)
        finally:
            _, old_error = old.communicate(timeout=10)
    assert old.returncode == 0, old_error
    assert holder.returncode == 0, holder_error
    assert third.returncode == 0, third_error


@pytest.mark.parametrize("current_role", ["new", "priority"])
def test_current_request_uses_second_slot_behind_legacy_waiter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, current_role: str
) -> None:
    monkeypatch.delenv(pyfltr.command.execution_slot.SLOTS_ENV, raising=False)
    repository = pathlib.Path(__file__).resolve().parents[2]
    legacy = _prepare_legacy(tmp_path, repository)
    worker = tmp_path / "worker.py"
    worker.write_text(_WORKER, encoding="utf-8")
    argv = [sys.executable, "-I", str(worker)]
    with subprocess.Popen(
        [*argv, "old", str(legacy), str(tmp_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    ) as old:
        try:
            _wait_for(tmp_path / "old-entered", old)
            with subprocess.Popen(
                [*argv, "old2", str(legacy), str(tmp_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE
            ) as old2:
                try:
                    _wait_for(tmp_path / "old2-waiting", old2)
                    with subprocess.Popen(
                        [*argv, current_role, "-", str(tmp_path)], stdout=subprocess.PIPE, stderr=subprocess.PIPE
                    ) as current:
                        _, current_error = current.communicate(timeout=30)
                    assert current.returncode == 0, current_error
                    assert (tmp_path / f"{current_role}-entered").exists()
                    assert not (tmp_path / f"{current_role}-waiting").exists()
                    assert not (tmp_path / "old2-entered").exists()
                    _, old_error = old.communicate(timeout=10)
                    _, old2_error = old2.communicate(timeout=30)
                finally:
                    old2.communicate(timeout=30)
        finally:
            old.communicate(timeout=10)
    assert old.returncode == 0, old_error
    assert old2.returncode == 0, old2_error
    assert (tmp_path / "old2-entered").exists()


@pytest.mark.timeout(120)
def test_pre_priority_two_slot_version_shares_capacity_and_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "2")
    repository = pathlib.Path(__file__).resolve().parents[2]
    base = _prepare_legacy(tmp_path, repository, _PRE_PRIORITY_COMMIT)
    worker = tmp_path / "worker.py"
    worker.write_text(_WORKER, encoding="utf-8")
    roles = ("old-holder-gated", "holder-gated", "old-waiter-gated", "priority-gated")
    runs: dict[str, helper.Run] = {}

    def entered(role: str) -> bool:
        return (tmp_path / f"{role}-entered").exists()

    def observed() -> str:
        launchers = {role: run.process.pid for role, run in runs.items()}
        markers = sorted(path.name for path in tmp_path.glob("*-entered"))
        return f"起動側PID: {launchers}\n取得済みの印: {markers}\n" + helper.describe(tmp_path / "mixed.log", *runs.values())

    with contextlib.ExitStack() as stack:
        try:
            for index, role in enumerate(roles):
                cwd = tmp_path / role
                cwd.mkdir()
                package = str(base) if role.startswith("old-") else "-"
                argv = [sys.executable, "-I", str(worker), role, package, str(tmp_path)]
                runs[role] = stack.enter_context(helper.start(argv, cwd))
                marker = tmp_path / f"{role}-{'entered' if index < 2 else 'waiting'}"
                helper.wait_for(marker.exists, expected=marker.name, observed=observed, timeout=20)
            older, holder, normal, priority = roles
            assert not entered(normal) and not entered(priority)
            (tmp_path / f"{holder}-release").touch()
            assert runs[holder].wait() == 0, observed()
            helper.wait_for(
                lambda: entered(normal) or entered(priority), expected="待機中の1件が進む", observed=observed, timeout=20
            )
            assert entered(normal) != entered(priority), observed()
            first, second = (normal, priority) if entered(normal) else (priority, normal)
            for role in (first, second):
                helper.wait_for(functools.partial(entered, role), expected=f"{role}が進む", observed=observed, timeout=20)
                expected_pids = {int((tmp_path / f"{owner}-pid").read_text(encoding="utf-8")) for owner in (older, role)}
                owners = pyfltr.command.execution_slot.read_owners(tmp_path / "locks")
                assert len(owners) == 2 and {owner.pid for owner in owners} == expected_pids, observed()
                (tmp_path / f"{role}-release").touch()
                assert runs[role].wait() == 0, observed()
            assert runs[older].process.poll() is None
            (tmp_path / f"{older}-release").touch()
            assert runs[older].wait() == 0, observed()
        finally:
            for role in roles:
                (tmp_path / f"{role}-release").touch()
    assert pathlib.Path(json.loads(runs[normal].stdout)["slot"]).resolve() == base / "pyfltr/command/execution_slot.py"


def _wait_for(path: pathlib.Path, process: subprocess.Popen[bytes]) -> None:
    deadline = time.monotonic() + 10
    while not path.exists():
        assert process.poll() is None, f"待機対象のプロセスが終了した: {path}"
        assert time.monotonic() < deadline, path
        time.sleep(0.01)
