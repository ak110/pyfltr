"""隔離したプロジェクトでCLI・MCPを実プロセスとして操作する。"""

import argparse
import json
import os
import pathlib
import queue
import subprocess
import sys
import tempfile
import threading
import typing

import tomlkit

import pyfltr
import pyfltr.command.mypy_cache


def cli(project: pathlib.Path, evidence: pathlib.Path, env: dict[str, str], *args: str) -> str:
    """CLIの出力と終了コードを保存する。"""
    result = subprocess.run(
        [sys.executable, "-m", "pyfltr", *args],
        cwd=project,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    (evidence / f"{args[0]}.json").write_text(
        json.dumps({"args": args, "exit": result.returncode, "stdout": result.stdout, "stderr": result.stderr}),
        encoding="utf-8",
    )
    result.check_returncode()
    return result.stdout


def mcp(
    project: pathlib.Path,
    evidence: pathlib.Path,
    env: dict[str, str],
    tool: str,
    *,
    run_target: tuple[str, str] = ("sample.txt", "probe"),
) -> dict[str, typing.Any]:
    """stdioの初期化と1件のツール呼出しを記録する。"""
    messages: queue.Queue[str | None] = queue.Queue()
    rpc_log = evidence / "rpc.jsonl"
    stderr_log = evidence / "server-stderr.log"

    def failure(stage: str, detail: object) -> RuntimeError:
        return RuntimeError(f"MCP {stage}: {detail}。{rpc_log} の送受信と {stderr_log} の診断を確認する。")

    with (
        rpc_log.open("w", encoding="utf-8") as transcript,
        stderr_log.open("w", encoding="utf-8") as stderr,
        subprocess.Popen(
            [sys.executable, "-m", "pyfltr", "mcp"],
            cwd=project,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr,
            text=True,
            encoding="utf-8",
        ) as process,
    ):
        stdin, stdout = process.stdin, process.stdout
        if stdin is None or stdout is None:
            raise failure("起動", "標準入出力に接続できない")

        def read() -> None:
            for line in stdout:
                messages.put(line)
            messages.put(None)

        def log(direction: str, message: object) -> None:
            print(json.dumps({direction: message}, ensure_ascii=False), file=transcript, flush=True)

        def send(method: str, params: dict[str, object], identifier: int | None = None) -> None:
            message: dict[str, object] = {"jsonrpc": "2.0", "method": method, "params": params}
            if identifier is not None:
                message["id"] = identifier
            log("send", message)
            try:
                stdin.write(json.dumps(message) + "\n")
                stdin.flush()
            except OSError as exc:
                raise failure(method, exc) from exc

        def receive(stage: str, identifier: int) -> dict[str, typing.Any]:
            for _ in range(30):
                try:
                    line = messages.get(timeout=15)
                except queue.Empty:
                    raise failure(stage, "15秒以内に応答を受け取れない") from None
                if line is None:
                    raise failure(stage, "応答を受け取る前に標準出力が閉じた")
                try:
                    message = json.loads(line)
                except ValueError as exc:
                    log("invalid", line)
                    raise failure(stage, "応答がJSONではない") from exc
                log("receive", message)
                if not isinstance(message, dict):
                    raise failure(stage, f"応答がJSON-RPCのオブジェクトではない（{type(message).__name__}）")
                if message.get("id") == identifier:
                    if "result" not in message:
                        raise failure(stage, message.get("error", "resultがない"))
                    result = message["result"]
                    if not isinstance(result, dict):
                        raise failure(stage, f"resultがオブジェクトではない（{type(result).__name__}）")
                    return result
            raise failure(stage, f"30件以内に応答ID {identifier} が見つからない")

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            send(
                "initialize",
                {
                    "protocolVersion": "2025-11-25",
                    "capabilities": {},
                    "clientInfo": {"name": "verify", "version": "1"},
                },
                1,
            )
            capabilities = receive("initialize", 1).get("capabilities", {})
            if not isinstance(capabilities, dict) or "tools" not in capabilities:
                raise failure("initialize", "tools能力がない")
            send("notifications/initialized", {})
            args: dict[str, object] = (
                {"paths": [run_target[0]], "commands": [run_target[1]], "work_dir": str(project), "no_cache": True}
                if tool == "run"
                else {"paths": [str(project / "sample.txt")], "pattern": "before", "replacement": "after", "show_changes": True}
            )
            send("tools/call", {"name": tool, "arguments": args}, 2)
            response = receive(f"tools/call ({tool})", 2)
            content = response.get("structuredContent", {})
            if not isinstance(content, dict):
                raise failure(f"tools/call ({tool})", f"structuredContentがオブジェクトではない（{type(content).__name__}）")
            if response.get("isError") or (
                content.get("exit_code") != 0 if tool == "run" else "after" not in json.dumps(content)
            ):
                raise failure(f"tools/call ({tool})", response)
        finally:
            stdin.close()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired as exc:
                    raise failure("終了", "停止後も10秒以内に終了を確認できない") from exc
            reader.join(timeout=5)
            log("exit", process.returncode)
        if process.returncode or reader.is_alive():
            raise failure("終了", f"終了コード={process.returncode}、受信スレッド稼働中={reader.is_alive()}")
        return content


def exercise(project: pathlib.Path, evidence: pathlib.Path, env: dict[str, str], operation: str) -> None:
    """入力を作り、操作結果をファイルの状態と照合する。"""
    sample = project / "sample.txt"
    sample.write_text("before\n", encoding="utf-8")
    (project / "check.py").write_text(
        "from pathlib import Path\nPath('checked').write_text(Path('sample.txt').read_text())\n",
        encoding="utf-8",
    )
    config = {
        "tool": {
            "pyfltr": {
                "custom-commands": {
                    "probe": {
                        "type": "linter",
                        "path": sys.executable,
                        "args": ["check.py"],
                        "targets": "*.txt",
                        "fast": True,
                        "pass-filenames": False,
                    }
                }
            }
        }
    }
    (project / "pyproject.toml").write_text(tomlkit.dumps(config), encoding="utf-8")
    expected = "before\n"
    observed = sample
    if operation in {"run", "ci", "fast"}:
        cli(project, evidence, env, operation, "sample.txt", "--commands=probe", "--no-cache", "--output-format=jsonl")
        observed = project / "checked"
    elif operation == "grep":
        cli(project, evidence, env, "grep", "before", "sample.txt", "--output-format=jsonl")
        if "before" not in json.loads((evidence / "grep.json").read_text(encoding="utf-8"))["stdout"]:
            raise RuntimeError("grep match missing")
    elif operation == "replace":
        cli(project, evidence, env, "replace", "before", "after", "sample.txt", "--output-format=jsonl")
        expected = "after\n"
    else:
        tool = operation.removeprefix("mcp-")
        mcp(project, evidence, env, tool)
        if tool == "run":
            observed = project / "checked"
    actual = observed.read_text(encoding="utf-8")
    (evidence / "observed.txt").write_text(actual, encoding="utf-8")
    if actual != expected:
        raise RuntimeError(f"{observed.name}: {actual!r} != {expected!r}")


def exercise_mypy(project: pathlib.Path, evidence: pathlib.Path, env: dict[str, str], *, via_mcp: bool) -> None:
    (project / "sample.py").write_text("value: int = 1\n", encoding="utf-8")
    (project / "mypy.ini").write_text("[mypy]\n", encoding="utf-8")
    (project / "pyproject.toml").write_text(
        '[tool.pyfltr]\nmypy = true\nmypy-runner = "direct"\nmypy-extend-args = ["--config-file=mypy.ini"]\n',
        encoding="utf-8",
    )
    env["PATH"] = f"{pathlib.Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"
    cache = pathlib.Path(env["MYPY_CACHE_DIR"])
    lock = pyfltr.command.mypy_cache.cache_lock_path(cache)
    try:
        if via_mcp:
            commands = mcp(project, evidence, env, "run", run_target=("sample.py", "mypy")).get("commands", [])
        else:
            stdout = cli(
                project,
                evidence,
                env,
                "run",
                "sample.py",
                "--commands=mypy",
                "--no-cache",
                "--no-quiet",
                "--output-format=jsonl",
            )
            commands = [record for line in stdout.splitlines() if (record := json.loads(line)).get("kind") == "command"]
    finally:
        (evidence / "mypy-lock.json").write_text(
            json.dumps(
                {"path": str(lock), "created": lock.is_file(), "inside_project": lock.resolve().is_relative_to(project)}
            ),
            encoding="utf-8",
        )
    if not any(command.get("command") == "mypy" and command.get("status") == "succeeded" for command in commands):
        raise RuntimeError("mypyの成功を確認できない。CLIまたはMCPの実行結果を確認する。")
    files = sorted(
        path.relative_to(cache).as_posix()
        for path in cache.rglob("*")
        if path.is_file() and not path.is_relative_to(lock.parent)
    )
    (evidence / "mypy-cache.json").write_text(json.dumps(files), encoding="utf-8")
    if not files or not lock.is_file() or not lock.resolve().is_relative_to(project):
        raise RuntimeError("実行後に一時プロジェクトのmypyキャッシュが見つからない。CLIまたはMCPの実行結果を確認する。")


def main() -> None:
    """新規の証拠ディレクトリを確保し、一時プロジェクトを後始末する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation", choices=["run", "ci", "fast", "grep", "replace", "mcp-run", "mcp-replace", "mypy", "mcp-mypy"]
    )
    parser.add_argument("evidence", type=pathlib.Path)
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    repo = pathlib.Path(__file__).resolve().parents[3]
    module = pathlib.Path(pyfltr.__file__).resolve()
    if module != repo / "pyfltr" / "__init__.py":
        raise RuntimeError(f"Wrong pyfltr: {module}")
    evidence.mkdir()
    with tempfile.TemporaryDirectory(dir=evidence.parent, prefix="pyfltr-verify-") as directory:
        project = pathlib.Path(directory)
        env = {
            **os.environ,
            "MYPY_CACHE_DIR": str(project / "mypy-cache"),
            "PYFLTR_CACHE_DIR": str(project / "cache"),
            "PYFLTR_GLOBAL_CONFIG": str(project / "global.toml"),
            "PYTHONPATH": str(repo),
            "PYTHONIOENCODING": "utf-8",
        }
        (project / "global.toml").touch()
        state = {key: env[key] for key in ("MYPY_CACHE_DIR", "PYFLTR_CACHE_DIR", "PYFLTR_GLOBAL_CONFIG", "PYTHONPATH")}
        (evidence / "state.json").write_text(json.dumps({"module": str(module), **state}), encoding="utf-8")
        cli(project, evidence, env, "--version")
        if args.operation in {"mypy", "mcp-mypy"}:
            exercise_mypy(project, evidence, env, via_mcp=args.operation == "mcp-mypy")
        else:
            exercise(project, evidence, env, args.operation)
    if project.exists():
        raise RuntimeError(f"Cleanup failed: {project}")
    (evidence / "cleanup.txt").write_text(f"removed: {project}\n", encoding="utf-8")
    print(evidence)


if __name__ == "__main__":
    main()
