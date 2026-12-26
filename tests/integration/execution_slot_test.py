import contextlib
import datetime as dt
import functools
import json
import os
import pathlib
import signal
import subprocess
import sys
import textwrap
import threading
import time

import pytest

import pyfltr.cli.main
import pyfltr.command.execution_slot
import pyfltr.command.stage_runner
import pyfltr.state.archive
from tests.conftest import write_slot_wait_worker
from tests.integration import concurrent_runs_helper as helper

_API_HOLDER_SCRIPT = """import os
import pathlib
import sys
import time

import pyfltr.command.execution_slot

log, release = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
with pyfltr.command.execution_slot.hold(label="external-check"):
    print(os.getpid(), flush=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(f"x start {time.time()}\\n")
    deadline = time.monotonic() + 120
    while not release.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError(release)
        time.sleep(0.02)
    with log.open("a", encoding="utf-8") as f:
        f.write(f"x end {time.time()}\\n")
"""

_PRIORITY_API_SCRIPT = """import subprocess
import sys

from pyfltr.command.execution_slot import hold

with hold(priority=True):
    subprocess.run([sys.executable, *sys.argv[1:]], check=True)
"""

_PRIORITY_MCP_CLIENT = """import asyncio
import json
import os
import sys

import mcp
import mcp.client.stdio


async def main():
    params = mcp.client.stdio.StdioServerParameters(
        command=sys.executable, args=["-m", "pyfltr", "mcp"], env=dict(os.environ)
    )
    async with mcp.client.stdio.stdio_client(params) as (reader, writer):
        async with mcp.ClientSession(reader, writer) as client:
            await client.initialize()
            result = await client.call_tool(
                "run", {
                    "paths": ["sample.txt"], "commands": ["slot-probe"], "no_cache": True,
                    "slot_priority": "short" not in sys.argv[1:], "slot_short": "short" in sys.argv[1:],
                }
            )
            assert not result.is_error, result
            print(json.dumps(result.structured_content))


asyncio.run(main())
"""

_SHORT_API_SCRIPT = """import subprocess
import sys

from pyfltr.command.execution_slot import hold

with hold(short=True):
    subprocess.run([sys.executable, *sys.argv[1:]], check=True)
"""


@pytest.fixture(autouse=True)
def _single_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "1")


def _assert_after(log: pathlib.Path, first: str, second: str) -> None:
    spans = helper.intervals(log)
    first_end = spans[first][1]
    assert first_end is not None, spans
    assert spans[second][0] >= first_end, spans


@pytest.mark.timeout(240)
@pytest.mark.parametrize("subcommand", ["run", "run-for-agent", "fast", "ci"])
def test_cli_runs_do_not_overlap(tmp_path: pathlib.Path, subcommand: str) -> None:
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-a"
    project_a = helper.make_project(tmp_path, "a", log=log, release=release)
    project_b = helper.make_project(tmp_path, "b", log=log, release=None)

    with helper.start(helper.pyfltr_argv("run"), project_a) as run_a:
        helper.wait_for(
            lambda: helper.started(log, "a"), expected="Aがツールの区間を開始する", observed=lambda: helper.describe(log, run_a)
        )
        with helper.start(helper.pyfltr_argv(subcommand, output_format="text", script=True), project_b) as run_b:
            helper.wait_for(
                lambda: helper.waiting_notified(run_b),
                expected="Bが実行枠の待機を通知する",
                observed=lambda: helper.describe(log, run_a, run_b),
            )
            assert not helper.started(log, "b")
            release.touch()
            assert run_a.wait() == 0, run_a.stderr
            assert run_b.wait() == 0, run_b.stderr
    _assert_after(log, "a", "b")
    assert f"cwd={project_a}" in run_b.stderr


@pytest.mark.timeout(240)
def test_cli_runs_overlap_with_two_slots(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    monkeypatch.delenv(pyfltr.command.execution_slot.SLOTS_ENV)
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-a"
    project_a = helper.make_project(tmp_path, "a", log=log, release=release)
    project_b = helper.make_project(tmp_path, "b", log=log, release=None)

    with helper.start(helper.pyfltr_argv("run"), project_a) as run_a:
        helper.wait_for(
            lambda: helper.started(log, "a"), expected="Aがツールの区間を開始する", observed=lambda: helper.describe(log, run_a)
        )
        with helper.start(helper.pyfltr_argv("run", output_format="text", script=True), project_b) as run_b:
            assert run_b.wait() == 0, run_b.stderr
            assert not helper.waiting_notified(run_b)
            spans = helper.intervals(log)
            assert spans["a"][1] is None, spans
            assert spans["b"][1] is not None, spans
            release.touch()
            assert run_a.wait() == 0, run_a.stderr


@pytest.mark.timeout(240)
@pytest.mark.usefixtures("_disable_faulthandler_timeout")
def test_short_validation_completes_while_next_normal_waits(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, subtests: pytest.Subtests
) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.RESERVE_SHORT_SLOT_ENV, "1")
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "2")
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-a"
    project_a = helper.make_project(tmp_path, "a", log=log, release=release)
    project_b = helper.make_project(tmp_path, "b", log=log, release=None)
    short_runs = {
        "cli": [*helper.pyfltr_argv("run"), "--slot-short"],
        "mcp": [sys.executable, "-c", _PRIORITY_MCP_CLIENT, "short"],
        "python": [
            sys.executable,
            "-c",
            _SHORT_API_SCRIPT,
            str(tmp_path / "probe.py"),
            str(helper.record_path(log, "python")),
            "python",
            "-",
            "0",
        ],
    }

    with helper.start(helper.pyfltr_argv("run"), project_a) as run_a, contextlib.ExitStack() as stack:
        try:
            helper.wait_for(
                lambda: helper.started(log, "a"), expected="Aが開始する", observed=lambda: helper.describe(log, run_a)
            )
            run_b = stack.enter_context(helper.start(helper.pyfltr_argv("run", output_format="text"), project_b))
            helper.wait_for(
                lambda: helper.waiting_notified(run_b),
                expected="Aが1枠だけ保持している間もBは待機する",
                observed=lambda: helper.describe(log, run_a, run_b),
            )
            owners = pyfltr.command.execution_slot.read_owners()
            assert len(owners) == 1
            for entry, argv in short_runs.items():
                with subtests.test(entry):
                    project = helper.make_project(tmp_path, entry, log=log, release=None)
                    with helper.start(argv, project) as run_short:
                        assert run_short.wait(timeout=60) == 0, helper.describe(log, run_a, run_b, run_short)
                    if entry != "python":
                        if entry == "mcp":
                            response = json.loads(run_short.stdout)
                            assert response["exit_code"] == 0
                            assert response["completion"] == "completed"
                            run_id = response["run_id"]
                        else:
                            run_id = helper.header_run_id(run_short)
                        archive = pyfltr.state.archive.ArchiveStore()
                        assert archive.read_meta(run_id)["exit_code"] == 0
                        assert f"probe output {entry}" in archive.read_tool_output(run_id, helper.PROBE_COMMAND)
                    spans = helper.intervals(log)
                    assert spans[entry][1] is not None, spans
                    assert spans["a"][1] is None and "b" not in spans, spans
                    assert run_a.process.poll() is None and run_b.process.poll() is None
                    assert pyfltr.command.execution_slot.read_owners() == owners
                    assert pyfltr.command.execution_slot.waiter_count() == 1
        finally:
            release.touch()
        assert run_a.wait() == 0, run_a.stderr
        assert run_b.wait() == 0, run_b.stderr
    assert helper.intervals(log)["b"][1] is not None
    _assert_after(log, "a", "b")
    for entry in short_runs:
        _assert_after(log, entry, "b")


@pytest.mark.timeout(240)
def test_mcp_run_waits_for_cli(tmp_path: pathlib.Path) -> None:
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-a"
    project_a = helper.make_project(tmp_path, "a", log=log, release=release)
    project_b = helper.make_project(tmp_path, "b", log=log, release=None)
    run_id = pyfltr.state.archive.generate_run_id()
    arguments = {"paths": ["sample.txt"], "commands": [helper.PROBE_COMMAND], "work_dir": str(project_b), "no_cache": True}
    request = tmp_path / "mcp-request.json"
    request.write_text(json.dumps({"arguments": arguments, "run_id": run_id}), encoding="utf-8")
    waiting = tmp_path / "slot-waiting"
    worker_script = write_slot_wait_worker(tmp_path / "worker.py", waiting)

    with helper.start(helper.pyfltr_argv("run"), project_a) as run_a:
        helper.wait_for(
            lambda: helper.started(log, "a"), expected="Aがツールの区間を開始する", observed=lambda: helper.describe(log, run_a)
        )
        with helper.start([sys.executable, "-I", str(worker_script), "tool_run"], project_b, stdin_path=request) as worker:
            # MCPは警告を応答へまとめて返すため、ワーカーが実行枠の待機を始めた通知を同期点にする。
            helper.wait_for(
                waiting.exists,
                expected="MCPワーカーが実行枠の待機を始める",
                observed=lambda: helper.describe(log, run_a, worker),
            )
            assert not helper.started(log, "b")
            release.touch()
            assert run_a.wait() == 0, run_a.stderr
            assert worker.wait() == 0, worker.stderr
    messages = [json.loads(line) for line in worker.stdout.splitlines() if line.strip()]
    responses = [message for message in messages if message.get("type") == "response"]
    assert len(responses) == 1, worker.stdout
    response = responses[0]["result"]
    assert response["run_id"] == run_id
    assert response["exit_code"] == 0
    assert [warning["source"] for warning in response["warnings"]] == ["execution-slot"]
    _assert_after(log, "a", "b")


@pytest.mark.timeout(240)
@pytest.mark.parametrize("entry", ["normal", "run", "fast", "mcp", "python"])
def test_slot_priority_starts_first_through_public_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, entry: str
) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "2")
    labels = ("holder", "stays", "normal1", "normal2", "late1", "late2")
    wait_order = labels[2:] if entry == "normal" else (*labels[4:], *labels[2:4])
    log = tmp_path / "intervals.log"
    releases = {name: tmp_path / f"release-{name}" for name in labels}
    projects = {name: helper.make_project(tmp_path, name, log=log, release=releases[name]) for name in labels}
    runs: dict[str, helper.Run] = {}
    if entry == "python":
        priority_argv = [
            sys.executable,
            "-c",
            _PRIORITY_API_SCRIPT,
            str(tmp_path / "probe.py"),
            str(helper.record_path(log, "late1")),
            "late1",
            str(releases["late1"]),
            "0",
        ]
    elif entry == "mcp":
        priority_argv = [sys.executable, "-c", _PRIORITY_MCP_CLIENT]
    elif entry == "normal":
        priority_argv = helper.pyfltr_argv("run", script=True)
    else:
        priority_argv = [*helper.pyfltr_argv(entry, script=True), "--slot-priority"]

    def observed() -> str:
        return helper.describe(log, *runs.values())

    def queued(count: int) -> bool:
        return pyfltr.command.execution_slot.waiter_count() == count

    with contextlib.ExitStack() as stack:
        try:
            for index, name in enumerate(labels):
                argv = priority_argv if name == "late1" else helper.pyfltr_argv("run")
                if name == "late2" and entry != "normal":
                    argv.append("--slot-priority")
                runs[name] = stack.enter_context(helper.start(argv, projects[name]))
                if index < 2:
                    helper.wait_for(
                        functools.partial(helper.started, log, name), expected=f"{name}が開始する", observed=observed
                    )
                else:
                    helper.wait_for(
                        functools.partial(queued, index - 1),
                        expected=f"{name}が待機列に入る",
                        observed=observed,
                    )
            assert set(helper.intervals(log)) == {"holder", "stays"}, observed()
            releases["holder"].touch()
            waiting = set(wait_order)
            for name in wait_order:
                helper.wait_for(
                    lambda: bool(waiting.intersection(helper.intervals(log))),
                    expected=f"{name}が開始する",
                    observed=observed,
                )
                assert waiting.intersection(helper.intervals(log)) == {name}, observed()
                waiting.remove(name)
                assert helper.intervals(log)["stays"][1] is None
                assert runs["stays"].process.poll() is None
                releases[name].touch()
                assert runs[name].wait() == 0, observed()
            releases["stays"].touch()
            for name in ("holder", "stays"):
                assert runs[name].wait() == 0, observed()
        finally:
            for path in releases.values():
                path.touch()
    order = ("holder", *wait_order)
    for previous, following in zip(order[:-1], order[1:], strict=True):
        _assert_after(log, previous, following)
    spans = helper.intervals(log)
    assert all(spans[name][1] is not None for name in labels), spans
    assert spans["stays"][1] == max(end for _, end in spans.values() if end is not None), spans
    if entry == "mcp":
        response = json.loads(runs["late1"].stdout)
        assert response["exit_code"] == 0
        assert response["completion"] == "completed"


@pytest.mark.timeout(120)
@pytest.mark.parametrize("reserve_short", [False, True])
def test_abnormal_exit_of_priority_waiter_leaves_normal_waiter_runnable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, reserve_short: bool
) -> None:
    if reserve_short:
        monkeypatch.setenv(pyfltr.command.execution_slot.RESERVE_SHORT_SLOT_ENV, "1")
        monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "2")
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-holder"
    holder_project = helper.make_project(tmp_path, "holder", log=log, release=release)
    normal_project = helper.make_project(tmp_path, "normal", log=log, release=None)
    priority_project = helper.make_project(tmp_path, "priority", log=log, release=None)
    with (
        helper.start(helper.pyfltr_argv("run"), holder_project) as holder,
        contextlib.ExitStack() as stack,
    ):
        try:
            helper.wait_for(
                lambda: helper.started(log, "holder"),
                expected="保持者が開始する",
                observed=lambda: helper.describe(log, holder),
            )
            runs = [
                stack.enter_context(helper.start(argv, project))
                for argv, project in (
                    (helper.pyfltr_argv("run", output_format="text"), normal_project),
                    ([*helper.pyfltr_argv("run", output_format="text"), "--slot-priority"], priority_project),
                )
            ]
            normal, priority = runs
            helper.wait_for(
                lambda: all(helper.waiting_notified(run) for run in runs),
                expected="通常と優先が待機する",
                observed=lambda: helper.describe(log, holder, *runs),
            )
            priority.process.kill()
            assert priority.wait() != 0
            assert not helper.started(log, "priority")
            release.touch()
            assert holder.wait() == 0, holder.stderr
            assert normal.wait() == 0, normal.stderr
        finally:
            release.touch()
    _assert_after(log, "holder", "normal")
    assert next(pyfltr.command.execution_slot.default_lock_dir().glob("execution.wait-*"), None) is None


@pytest.mark.timeout(240)
def test_nested_children_inherit_slot(tmp_path: pathlib.Path) -> None:
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-p"
    project_c = helper.make_project(tmp_path, "c", log=log, release=None)
    project_d = helper.make_project(tmp_path, "d", log=log, release=None)
    nested = tmp_path / "nested.py"
    nested.write_text(
        textwrap.dedent(
            """
            import pathlib
            import subprocess
            import sys
            import time

            log, child_project, release = pathlib.Path(sys.argv[1]), sys.argv[2], pathlib.Path(sys.argv[3])
            with log.open("a", encoding="utf-8") as f:
                f.write(f"p start {time.time()}\\n")
            child = subprocess.run(
                [sys.executable, "-m", "pyfltr", "run", "--commands=slot-probe", "--output-format=jsonl", "."],
                cwd=child_project,
                timeout=120,
                check=False,
            )
            # 祖先が保持中なら継承して即座に入る。継承できなければ中断判定でWaitAbortedになり非0で終わる。
            api = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import pyfltr.command.execution_slot as s\\nwith s.hold(should_abort=lambda: True): print('api ok')",
                ],
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            print(f"child={child.returncode} api={api.returncode} {api.stdout.strip()}", flush=True)
            with log.open("a", encoding="utf-8") as f:
                f.write(f"n start {time.time()}\\n")
            deadline = time.monotonic() + 120
            while not release.exists():
                if time.monotonic() >= deadline:
                    raise TimeoutError(release)
                time.sleep(0.02)
            with log.open("a", encoding="utf-8") as f:
                f.write(f"p end {time.time()}\\n")
            sys.exit(0 if child.returncode == 0 and api.returncode == 0 else 1)
            """
        ),
        encoding="utf-8",
    )
    nested_command = {
        "nested": {
            "type": "tester",
            "path": sys.executable,
            "args": [str(nested), str(helper.record_path(log, "p")), str(project_c), str(release)],
            "targets": "*.txt",
            "pass-filenames": False,
        }
    }
    project_p = helper.make_project(tmp_path, "p", log=log, release=None, extra_commands=nested_command)

    with helper.start(helper.pyfltr_argv("run", commands="nested"), project_p) as run_p:
        helper.wait_for(
            lambda: "n" in helper.intervals(log),
            expected="親の検証コマンドが子の実行を終える",
            observed=lambda: helper.describe(log, run_p),
        )
        with helper.start(helper.pyfltr_argv("run", output_format="text"), project_d) as run_d:
            helper.wait_for(
                lambda: helper.waiting_notified(run_d),
                expected="Dが実行枠の待機を通知する",
                observed=lambda: helper.describe(log, run_p, run_d),
            )
            assert not helper.started(log, "d")
            release.touch()
            assert run_p.wait() == 0, run_p.stdout
            assert run_d.wait() == 0, run_d.stderr
    spans = helper.intervals(log)
    p_end = spans["p"][1]
    assert p_end is not None
    assert spans["p"][0] <= spans["c"][0] and spans["c"][1] is not None and spans["c"][1] <= p_end, spans
    _assert_after(log, "p", "d")


@pytest.mark.skipif(os.name == "nt", reason="待機中のプロセスへSIGINTを送る経路はPOSIXで検証する")
@pytest.mark.timeout(240)
def test_interrupt_while_waiting(tmp_path: pathlib.Path) -> None:
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-a"
    project_a = helper.make_project(tmp_path, "a", log=log, release=release)
    project_b = helper.make_project(tmp_path, "b", log=log, release=None)

    with helper.start(helper.pyfltr_argv("run"), project_a) as run_a:
        helper.wait_for(
            lambda: helper.started(log, "a"), expected="Aがツールの区間を開始する", observed=lambda: helper.describe(log, run_a)
        )
        with helper.start(helper.pyfltr_argv("run", output_format="text"), project_b) as run_b:
            helper.wait_for(
                lambda: helper.waiting_notified(run_b),
                expected="Bが実行枠の待機を通知する",
                observed=lambda: helper.describe(log, run_a, run_b),
            )
            run_b.process.send_signal(signal.SIGINT)
            assert run_b.wait() != 0
        release.touch()
        assert run_a.wait() == 0, run_a.stderr
    assert not helper.started(log, "b")


@pytest.mark.timeout(240)
@pytest.mark.parametrize(("exit_code", "timeout"), [pytest.param(1, None, id="failed"), pytest.param(0, 8, id="timeout")])
def test_slot_released_after_failure_and_timeout(tmp_path: pathlib.Path, exit_code: int, timeout: int | None) -> None:
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-a"
    extra = {"command-timeout": timeout} if timeout is not None else {}
    project_a = helper.make_project(tmp_path, "a", log=log, release=release, exit_code=exit_code, extra_config=extra)
    project_b = helper.make_project(tmp_path, "b", log=log, release=None)

    with helper.start(helper.pyfltr_argv("run"), project_a) as run_a:
        helper.wait_for(
            lambda: helper.started(log, "a"), expected="Aがツールの区間を開始する", observed=lambda: helper.describe(log, run_a)
        )
        with helper.start(helper.pyfltr_argv("run", output_format="text"), project_b) as run_b:
            helper.wait_for(
                lambda: helper.waiting_notified(run_b),
                expected="Bが実行枠の待機を通知する",
                observed=lambda: helper.describe(log, run_a, run_b),
            )
            if timeout is None:
                release.touch()
            assert run_a.wait() == 1, run_a.stderr
            assert run_b.wait() == 0, run_b.stderr
    release.touch()
    spans = helper.intervals(log)
    last_alive = spans["a"][1] if timeout is None else helper.last_tick(log, "a")
    assert last_alive is not None, spans
    assert spans["b"][0] >= last_alive, spans


@pytest.mark.timeout(240)
def test_api_holder_excludes_pyfltr_run(tmp_path: pathlib.Path) -> None:
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-x"
    holder_dir = tmp_path / "x"
    holder_dir.mkdir()
    script = holder_dir / "holder.py"
    script.write_text(_API_HOLDER_SCRIPT, encoding="utf-8")
    project_b = helper.make_project(tmp_path, "b", log=log, release=None)

    with helper.start([sys.executable, str(script), str(helper.record_path(log, "x")), str(release)], holder_dir) as holder:
        helper.wait_for(
            lambda: helper.started(log, "x"),
            expected="APIの保持者が区間を開始する",
            observed=lambda: helper.describe(log, holder),
        )
        with helper.start(helper.pyfltr_argv("run", output_format="text"), project_b) as run_b:
            helper.wait_for(
                lambda: helper.waiting_notified(run_b),
                expected="Bが実行枠の待機を通知する",
                observed=lambda: helper.describe(log, holder, run_b),
            )
            assert not helper.started(log, "b")
            release.touch()
            assert holder.wait() == 0, holder.stderr
            assert run_b.wait() == 0, run_b.stderr
    # Windowsの仮想環境の`python.exe`は本体を子プロセスで起動するため、保持者が自ら報告したpidと比べる。
    assert f"pid={holder.stdout.strip()}" in run_b.stderr
    _assert_after(log, "x", "b")


def _show_run_timing(run_id: str, *, cwd: pathlib.Path) -> dict:
    completed = subprocess.run(
        [sys.executable, "-m", "pyfltr", "show-run", run_id, "--output-format=json"],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    return {**payload["timing"], "commands": payload["commands"]}


def _iso(timestamp: float) -> str:
    return dt.datetime.fromtimestamp(timestamp, dt.UTC).isoformat()


@pytest.mark.timeout(240)
def test_cli_records_slot_wait_and_body(tmp_path: pathlib.Path) -> None:
    log = tmp_path / "intervals.log"
    release = tmp_path / "release-a"
    project_a = helper.make_project(tmp_path, "a", log=log, release=release)
    project_b = helper.make_project(tmp_path, "b", log=log, release=None)

    with helper.start(helper.pyfltr_argv("run"), project_a) as run_a:
        helper.wait_for(
            lambda: helper.started(log, "a"), expected="Aがツールの区間を開始する", observed=lambda: helper.describe(log, run_a)
        )
        with helper.start(helper.pyfltr_argv("run"), project_b) as run_b:
            helper.wait_for(
                lambda: any(record.get("kind") == "header" for record in run_b.records()),
                expected="Bが実行を開始する",
                observed=lambda: helper.describe(log, run_a, run_b),
            )
            time.sleep(1.0)
            assert not helper.started(log, "b")
            release.touch()
            assert run_a.wait() == 0, run_a.stderr
            assert run_b.wait() == 0, run_b.stderr

    helper.intervals(log)
    control = _show_run_timing(helper.header_run_id(run_a), cwd=project_a)
    waited = _show_run_timing(helper.header_run_id(run_b), cwd=project_b)
    for timing in (control, waited):
        assert timing["measured"], timing
        assert timing["unfinished_slot_waits"] == 0, timing
        assert [(wait["kind"], wait["sequence"], wait["outcome"]) for wait in timing["slot_waits"]] == [
            ("initial", 0, "acquired")
        ], timing
    waited_wait = waited["slot_waits"][0]
    assert waited_wait["elapsed"] >= 1.0, waited
    assert control["slot_wait_total"] < waited["slot_wait_total"], (control, waited)
    body = waited["commands"][0]
    assert body["started_at"] >= waited_wait["finished_at"], waited
    assert body["finished_at"] >= body["started_at"], waited
    assert waited["run_elapsed"] >= waited["slot_wait_total"] + body["elapsed"], waited


@pytest.mark.timeout(120)
def test_cli_reports_slot_wait_progress_and_resume(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project = helper.make_project(tmp_path, "a", log=tmp_path / "intervals.log", release=None)
    monkeypatch.setattr(pyfltr.command.stage_runner, "_SLOT_PROGRESS_DELAY", 0.2)
    monkeypatch.setattr(pyfltr.command.stage_runner, "_SLOT_PROGRESS_INTERVAL", 0.2)
    holding = threading.Event()
    release = threading.Event()
    messages = 0
    # pylint: disable-next=protected-access  # 次の文面を作る時点で、1回目の表示は終わっている。
    waiting_message = pyfltr.command.stage_runner._slot_waiting_message

    def _release_after_first_message(elapsed: float, done: int, total: int) -> str:
        nonlocal messages
        messages += 1
        if messages == 2:
            release.set()
        return waiting_message(elapsed, done, total)

    monkeypatch.setattr(pyfltr.command.stage_runner, "_slot_waiting_message", _release_after_first_message)

    def _holder() -> None:
        with pyfltr.command.execution_slot.hold(label="external-check"):
            holding.set()
            release.wait(60)

    thread = threading.Thread(target=_holder)
    thread.start()
    try:
        assert holding.wait(30)
        returncode = pyfltr.cli.main.run(
            ["run", f"--commands={helper.PROBE_COMMAND}", "--output-format=text", "--work-dir", str(project), str(project)]
        )
    finally:
        release.set()
        thread.join(30)
    out = capsys.readouterr().out
    assert returncode == 0
    assert "実行枠の取得を待っています" in out
    assert f"pid={os.getpid()}、" in out
    assert "external-check" not in out
    assert "execution.owner.json" in out
    assert "残り時間の見込みは" in out
    assert "実行枠を取得しました" in out


@pytest.mark.timeout(120)
def test_cli_without_candidate_targets_does_not_wait(tmp_path: pathlib.Path) -> None:
    project = helper.make_project(tmp_path, "a", log=tmp_path / "intervals.log", release=None)
    readme = project / "README.md"
    readme.write_text("# a\n", encoding="utf-8")
    holder_release = tmp_path / "release-holder"
    holder_script = tmp_path / "holder.py"
    holder_script.write_text(_API_HOLDER_SCRIPT, encoding="utf-8")
    with subprocess.Popen(
        [sys.executable, str(holder_script), str(tmp_path / "holder.log"), str(holder_release)],
        stdout=subprocess.PIPE,
        text=True,
    ) as holder:
        try:
            assert holder.stdout is not None
            holder.stdout.readline()
            completed = subprocess.run(
                [*helper.pyfltr_argv("fast", output_format="jsonl")[:-1], str(readme)],
                cwd=project,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
        finally:
            holder_release.touch()
            holder.wait(30)
    assert completed.returncode == 0, completed.stderr
    records = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
    commands = [record for record in records if record["kind"] == "command"]
    assert [(record["command"], record["status"]) for record in commands] == [(helper.PROBE_COMMAND, "skipped")]
    run_id = next(str(record["run_id"]) for record in records if record["kind"] == "header")
    timing = _show_run_timing(run_id, cwd=project)
    assert timing["slot_waits"] == [], timing
