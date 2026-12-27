import contextlib
import json
import os
import pathlib
import queue
import subprocess
import sys
import threading
import time
import typing

import anyio
import mcp
import mcp_types
import psutil
import pytest
import tomlkit

import pyfltr.cli.mcp_server
import pyfltr.command.execution_slot
import pyfltr.state.archive
from tests.conftest import write_slot_wait_worker


class _Client:
    def __init__(self, process: subprocess.Popen[str]) -> None:
        self.process = process
        self.messages: queue.Queue[dict[str, typing.Any]] = queue.Queue()
        self.pending: dict[int, dict[str, typing.Any]] = {}
        self.errors: list[Exception] = []
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self) -> None:
        assert self.process.stdout is not None
        try:
            for line in self.process.stdout:
                self.messages.put(json.loads(line))
        except (OSError, ValueError) as exc:
            self.errors.append(exc)

    def send(self, method: str, params: dict[str, typing.Any], identifier: int | None = None) -> None:
        message: dict[str, typing.Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if identifier is not None:
            message["id"] = identifier
        assert self.process.stdin is not None
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()

    def receive(self, identifier: int) -> dict[str, typing.Any]:
        deadline = time.monotonic() + 15
        while identifier not in self.pending:
            message = self.messages.get(timeout=max(0.01, deadline - time.monotonic()))
            if "id" in message:
                self.pending[message["id"]] = message
            if time.monotonic() >= deadline and identifier not in self.pending:
                raise TimeoutError(identifier)
        return self.pending.pop(identifier)


@contextlib.contextmanager
def _client(root: pathlib.Path, server_argv: list[str]) -> typing.Generator[_Client, None, None]:
    env = dict(os.environ)
    env["PYFLTR_CACHE_DIR"] = str(root / "cache")
    env["PYFLTR_GLOBAL_CONFIG"] = str(root / "global.toml")
    with (
        (root / "server-stderr.log").open("w", encoding="utf-8") as stderr,
        subprocess.Popen(
            server_argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            cwd=root,
            env=env,
            text=True,
            encoding="utf-8",
        ) as process,
    ):
        client = _Client(process)
        try:
            client.send(
                "initialize",
                {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
                1,
            )
            assert "result" in client.receive(1)
            client.send("notifications/initialized", {})
            yield client
        finally:
            for work_dir in root.glob("project-*"):
                (work_dir / "release").touch()
            assert process.stdin is not None
            process.stdin.close()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait(timeout=10)
            client.reader.join(timeout=5)
        assert not client.reader.is_alive()
        assert not client.errors


_BLOCKING_SCRIPT = """import json
import os
import pathlib
import subprocess
import sys
import time

root = pathlib.Path(sys.argv[1])


def wait_release():
    deadline = time.monotonic() + 30
    while not (root / "release").exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("release")
        time.sleep(0.01)


if len(sys.argv) == 2:
    with subprocess.Popen([sys.executable, __file__, str(root), "child"], start_new_session=os.name != "nt") as child:
        pids = root / "started.json.tmp"
        pids.write_text(json.dumps({"parent": os.getpid(), "child": child.pid}), encoding="utf-8")
        pids.replace(root / "started.json")
        try:
            wait_release()
        finally:
            # 解放待ちが失敗しても子を残さない。子は同じ解放待ちで終わる。
            if child.poll() is None:
                child.kill()
    (root / "finished").touch()
else:
    (root / "child-started").touch()
    wait_release()
"""


def _project(root: pathlib.Path, name: str) -> pathlib.Path:
    project = root / name
    project.mkdir()
    helper = project / "blocking.py"
    helper.write_text(_BLOCKING_SCRIPT, encoding="utf-8")
    after = project / "after.py"
    after.write_text("import pathlib\npathlib.Path('after-started').touch()\n", encoding="utf-8")
    (project / "sample.txt").write_text("value\n", encoding="utf-8")
    config = {
        "tool": {
            "pyfltr": {
                "respect-gitignore": False,
                "custom-commands": {
                    "slow-format": {
                        "type": "formatter",
                        "path": sys.executable,
                        "args": [str(helper), str(project)],
                        "targets": "*.txt",
                        "pass-filenames": False,
                    },
                    "after-check": {
                        "type": "linter",
                        "path": sys.executable,
                        "args": [str(after)],
                        "targets": "*.txt",
                        "pass-filenames": False,
                    },
                },
            }
        },
    }
    (project / "pyproject.toml").write_text(tomlkit.dumps(config), encoding="utf-8")
    return project


_SLOT_WAIT_SERVER = """import pathlib
import sys

import anyio

import pyfltr.cli.main
import pyfltr.cli.run_storage

_open_process = anyio.open_process
_interrupt_archive = pyfltr.cli.run_storage.interrupt_archive
_interrupted = {interrupted!r}


async def _open(command, **kwargs):
    # 公開のワーカー起動引数のうち処理名だけを引き継ぎ、待機の観測を加えたワーカーを起動する。
    return await _open_process([command[0], "-I", {worker!r}, command[-1]], **kwargs)


def _interrupt_and_mark(*args, **kwargs):
    _interrupt_archive(*args, **kwargs)
    pathlib.Path(_interrupted).touch()


anyio.open_process = _open
if _interrupted is not None:
    pyfltr.cli.run_storage.interrupt_archive = _interrupt_and_mark
sys.argv = [sys.argv[0], "mcp"]
pyfltr.cli.main.main()
"""


def _slot_wait_server(root: pathlib.Path, marker: pathlib.Path, *, interrupted: pathlib.Path | None = None) -> list[str]:
    worker = write_slot_wait_worker(root / "slot_wait_worker.py", marker)
    server = root / "slot_wait_server.py"
    server.write_text(
        _SLOT_WAIT_SERVER.format(worker=str(worker), interrupted=str(interrupted) if interrupted is not None else None),
        encoding="utf-8",
    )
    return [sys.executable, str(server)]


def _wait_for(predicate: typing.Callable[[], bool], observed: typing.Callable[[], str] | None = None) -> None:
    deadline = time.monotonic() + 15
    while not predicate():
        if time.monotonic() >= deadline:
            detail = f"観測した状態:\n{observed()}" if observed is not None else ""
            raise TimeoutError(f"観測条件へ到達しませんでした。{detail}")
        time.sleep(0.01)


def _describe_slot_wait(root: pathlib.Path, waiting: pathlib.Path, client: _Client) -> str:
    stderr = root / "server-stderr.log"
    stderr_text = stderr.read_text(encoding="utf-8") if stderr.exists() else "（未作成）"
    return "\n".join(
        [
            f"待機の印 {waiting}: {'あり' if waiting.exists() else 'なし'}",
            f"サーバーとワーカーの標準エラー {stderr}:\n{stderr_text}",
            f"未回収の応答: {client.pending!r}",
            f"サーバーの終了コード: {client.process.poll()}",
        ]
    )


def _running(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def _run_request(client: _Client, identifier: int, project: pathlib.Path) -> None:
    client.send(
        "tools/call",
        {
            "name": "run",
            "arguments": {
                "paths": ["sample.txt"],
                "commands": ["slow-format", "after-check"],
                "work_dir": str(project),
                "no_cache": True,
            },
        },
        identifier,
    )


_ORPHAN_SCRIPT = """import json, os, pathlib, signal, sys, time
root = pathlib.Path(sys.argv[1])
parent = os.getpid()
if os.fork():
    os._exit(0)
signal.signal(signal.SIGTERM, signal.SIG_IGN)
pids = root / "started.json.tmp"
pids.write_text(json.dumps({"parent": parent, "child": os.getpid()}), encoding="utf-8")
pids.replace(root / "started.json")
(root / "child-started").touch()
deadline = time.monotonic() + 30
while not (root / "release").exists() and time.monotonic() < deadline:
    time.sleep(0.01)
(root / "finished").touch()
"""


@pytest.mark.parametrize("orphan", [False, pytest.param(True, marks=pytest.mark.skipif(os.name == "nt", reason="forkを使う"))])
def test_stdio_remains_responsive_and_cancels_only_owned_process_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, orphan: bool
) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "1")
    first = _project(tmp_path, "project-first")
    second = _project(tmp_path, "project-second")
    waiting = tmp_path / "slot-waiting"
    interrupted = tmp_path / "archive-interruption-recorded"
    if orphan:
        (first / "blocking.py").write_text(_ORPHAN_SCRIPT, encoding="utf-8")

    with _client(tmp_path, _slot_wait_server(tmp_path, waiting, interrupted=interrupted)) as client:
        _run_request(client, 2, first)
        _wait_for(lambda: (first / "child-started").exists() and (first / "started.json").exists())
        first_pids = json.loads((first / "started.json").read_text(encoding="utf-8"))
        _run_request(client, 3, second)
        client.send("ping", {}, 4)
        assert "result" in client.receive(4)
        assert not (first / "release").exists() and not (second / "release").exists()
        client.send(
            "tools/call",
            {
                "name": "grep",
                "arguments": {
                    "paths": [str(tmp_path / "missing.txt")],
                    "pattern": "value",
                    "no_exclude": True,
                    "no_gitignore": True,
                },
            },
            5,
        )
        grep = client.receive(5)["result"]["structuredContent"]
        assert grep["warnings"]
        assert not (second / "started.json").exists()
        _wait_for(waiting.exists, observed=lambda: _describe_slot_wait(tmp_path, waiting, client))
        client.send("notifications/cancelled", {"requestId": 2})
        _wait_for(lambda: (second / "child-started").exists() and (second / "started.json").exists())
        _wait_for(interrupted.exists)
        store = pyfltr.state.archive.ArchiveStore(cache_root=tmp_path / "cache")
        run_id = next(summary.run_id for summary in store.list_runs() if summary.cwd == str(first.resolve()))
        assert store.read_meta(run_id)["interruption_reason"] == "mcp_cancelled"
        assert not any(_running(pid) for pid in first_pids.values())
        second_pids = json.loads((second / "started.json").read_text(encoding="utf-8"))
        assert all(_running(pid) for pid in second_pids.values())
        assert not (first / "finished").exists()
        assert not (first / "after-started").exists()
        (second / "release").touch()
        completed = client.receive(3)["result"]["structuredContent"]
        assert completed["exit_code"] == 0
        assert [warning["source"] for warning in completed["warnings"]] == ["execution-slot"]
        assert (second / "after-started").exists()
        client.send("tools/call", {"name": "list_runs", "arguments": {}}, 6)
        assert "result" in client.receive(6)
        assert 2 not in client.pending


def test_stdio_records_cancelled_run_waiting_for_slot(monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "1")
    first = _project(tmp_path, "project-first")
    second = _project(tmp_path, "project-second")
    first_cwd = str(first.resolve())
    second_cwd = str(second.resolve())
    store = pyfltr.state.archive.ArchiveStore(cache_root=tmp_path / "cache")
    waiting = tmp_path / "slot-waiting"
    interrupted = tmp_path / "archive-interruption-recorded"

    with _client(tmp_path, _slot_wait_server(tmp_path, waiting, interrupted=interrupted)) as client:
        _run_request(client, 2, first)
        _wait_for((first / "child-started").exists)
        _run_request(client, 3, second)
        # Windowsではmeta.jsonの置換と読取りが競合する。待機通知は区間開始の記録より後に出る。 pyfltr: allow-comment
        _wait_for(waiting.exists, observed=lambda: _describe_slot_wait(tmp_path, waiting, client))
        run_id = next(summary.run_id for summary in store.list_runs() if summary.cwd == second_cwd)
        meta = store.read_meta(run_id)
        waits = meta[pyfltr.state.archive.SLOT_WAITS_META_KEY]
        assert meta["status"] == "running" and waits and waits[0].get("finished_at") is None
        client.send("notifications/cancelled", {"requestId": 3})
        _wait_for(interrupted.exists, observed=lambda: _describe_slot_wait(tmp_path, waiting, client))
        assert store.read_meta(run_id)["status"] == "interrupted"
        assert not (second / "started.json").exists()
        assert not (first / "finished").exists()

        client.send("tools/call", {"name": "list_runs", "arguments": {}}, 4)
        mcp_list = client.receive(4)["result"]["structuredContent"]["result"]
        client.send("tools/call", {"name": "show_run", "arguments": {"run_id": run_id}}, 5)
        mcp_detail = client.receive(5)["result"]["structuredContent"]["meta"]
        env = {**os.environ, "PYFLTR_CACHE_DIR": str(tmp_path / "cache")}
        cli_results = [
            json.loads(
                subprocess.check_output(
                    [sys.executable, "-m", "pyfltr", *args, "--output-format=json"],
                    env=env,
                    encoding="utf-8",
                    timeout=10,
                )
            )
            for args in (["list-runs"], ["show-run", run_id])
        ]
        for listing in (mcp_list, cli_results[0]["runs"]):
            assert any(row["cwd"] == first_cwd and row["status"] == "running" for row in listing)
        summaries = [next(row for row in listing if row["run_id"] == run_id) for listing in (mcp_list, cli_results[0]["runs"])]
        for summary in [*summaries, mcp_detail, cli_results[1]["meta"]]:
            assert summary["status"] == "interrupted"
            assert summary["interruption_reason"] == "mcp_cancelled"
            assert summary["finished_at"] == mcp_detail["finished_at"]
            assert summary["finished_at"] is not None
            assert summary.get("exit_code") is None

        (first / "release").touch()
        completed = client.receive(2)["result"]["structuredContent"]
        assert completed["exit_code"] == 0
        assert store.read_meta(completed["run_id"])["status"] == "completed"


_NON_REAPING_LAUNCHER = """import ctypes
import subprocess
import sys

PR_SET_CHILD_SUBREAPER = 36
if ctypes.CDLL(None, use_errno=True).prctl(PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
    raise OSError(ctypes.get_errno(), "prctl")
sys.exit(subprocess.call(sys.argv[1:]))
"""


@pytest.mark.skipif(sys.platform != "linux", reason="親を失ったプロセスの引き取り先を変えるprctlはLinux専用")
def test_stdio_cancel_does_not_wait_for_unreaped_descendants(tmp_path: pathlib.Path) -> None:
    project = _project(tmp_path, "project-first")
    interrupted = tmp_path / "archive-interruption-recorded"
    launcher = tmp_path / "launcher.py"
    launcher.write_text(_NON_REAPING_LAUNCHER, encoding="utf-8")
    server = _slot_wait_server(tmp_path, tmp_path / "slot-waiting", interrupted=interrupted)

    with _client(tmp_path, [sys.executable, str(launcher), *server]) as client:
        _run_request(client, 2, project)
        _wait_for(lambda: (project / "child-started").exists() and (project / "started.json").exists())
        child = json.loads((project / "started.json").read_text(encoding="utf-8"))["child"]
        cancelled_at = time.monotonic()
        client.send("notifications/cancelled", {"requestId": 2})
        _wait_for(interrupted.exists)
        elapsed = time.monotonic() - cancelled_at
        assert psutil.Process(child).status() == psutil.STATUS_ZOMBIE
        # 停止の待ちの上限は1回5秒で、ゾンビを待つと必ずこれを超える。 pyfltr: allow-comment
        assert elapsed < 5


@pytest.mark.asyncio
@pytest.mark.parametrize("encoding", ["cp1252", "cp932"])
async def test_mcp_worker_uses_utf8_with_non_utf8_standard_streams(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, encoding: str
) -> None:
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(tmp_path / "cache"))
    sample = tmp_path / "sample.txt"
    sample.write_text("日本語\n", encoding="utf-8")
    wrapper = tmp_path / "worker_streams.py"
    wrapper.write_text(
        "import sys\nimport pyfltr.cli.mcp_worker\n"
        f"sys.stdin.reconfigure(encoding={encoding!r})\n"
        f"sys.stdout.reconfigure(encoding={encoding!r})\n"
        "sys.exit(pyfltr.cli.mcp_worker.main())\n",
        encoding="utf-8",
    )
    open_process = anyio.open_process

    async def _open(command: list[str], **kwargs: typing.Any) -> anyio.abc.Process:
        return await open_process([command[0], "-I", str(wrapper), command[-1]], **kwargs)

    monkeypatch.setattr(anyio, "open_process", _open)
    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        result = await client.call_tool(
            "grep",
            {"paths": [str(sample)], "pattern": "日本語", "no_exclude": True, "no_gitignore": True},
        )
        assert not result.is_error
        assert result.structured_content is not None
        assert result.structured_content["matches"][0]["match_text"] == "日本語"
        failure = await client.call_tool("show_run_output", {"run_id": "nonexistent", "commands": ["ruff-check"]})
        assert failure.is_error
        assert any(
            "run_id が見つかりません" in content.text
            for content in failure.content
            if isinstance(content, mcp_types.TextContent)
        )


@pytest.mark.asyncio
async def test_run_reports_progress_per_completed_command(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "sample.txt").write_text("value\n", encoding="utf-8")
    commands = {
        name: {"type": "linter", "path": sys.executable, "args": ["-c", "pass"], "targets": "*.txt", "pass-filenames": False}
        for name in ("first-check", "second-check", "third-check")
    }
    config = {"tool": {"pyfltr": {"respect-gitignore": False, "custom-commands": commands}}}
    (tmp_path / "pyproject.toml").write_text(tomlkit.dumps(config), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    received: list[tuple[float, float | None, str | None]] = []

    async def _on_progress(progress: float, total: float | None, message: str | None) -> None:
        received.append((progress, total, message))

    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        arguments = {"paths": ["sample.txt"], "commands": list(commands), "work_dir": str(tmp_path), "no_cache": True}
        result = await client.call_tool("run", arguments, progress_callback=_on_progress)
        without_callback = await client.call_tool("run", arguments)

    assert not result.is_error and not without_callback.is_error
    assert result.structured_content is not None and without_callback.structured_content is not None
    assert result.structured_content["exit_code"] == without_callback.structured_content["exit_code"] == 0
    assert [(value, total) for value, total, _ in received] == [(1, 3), (2, 3), (3, 3)]
    assert sorted(str(message) for _, _, message in received) == [f"{name}: succeeded" for name in sorted(commands)]
