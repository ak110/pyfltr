import asyncio
import contextlib
import inspect
import json
import logging
import os
import signal
import sys
import typing

import mcp.server.mcpserver.exceptions
import pydantic
import ulid

import pyfltr.cli.mcp_run_tools
import pyfltr.cli.mcp_server
import pyfltr.cli.run_storage
import pyfltr.command.process


def main() -> int:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, format="%(levelname)s: %(message)s")
    if len(sys.argv) != 2 or sys.argv[1] not in pyfltr.cli.mcp_server.TOOL_HANDLERS:
        sys.stderr.write("MCPワーカーの処理名が不正です。サーバーから起動してください。\n")
        return 1
    handler = pyfltr.cli.mcp_server.TOOL_HANDLERS[sys.argv[1]]
    # 処理中は標準出力を標準エラーへ向けるため、親へ送る行は元の標準出力へ直接書く。 pyfltr: allow-comment
    stdout = sys.stdout.buffer

    def send(message: dict[str, typing.Any]) -> None:
        stdout.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
        stdout.flush()

    # IPCは親がUTF-8のバイト列で送る。Windowsの標準入出力の既定文字コードへ委ねない。
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8"))
        run_id = request["run_id"]
        if sys.argv[1] == "tool_run" and run_id is not None:
            pyfltr.cli.run_storage.worker_run_id.set(str(ulid.ULID.from_str(run_id)))
        if sys.argv[1] == "tool_run":
            if os.name == "posix":
                # サーバーが5秒後にワーカーを強制終了する前に、親を失った子もグループごと止める。 pyfltr: allow-comment
                signal.signal(signal.SIGTERM, lambda *_: pyfltr.command.process.interrupt_worker(timeout=1.0))
            pyfltr.cli.mcp_run_tools.progress_sink.set(
                lambda done, total, message: send({"type": "progress", "progress": done, "total": total, "message": message})
            )
        with contextlib.redirect_stdout(sys.stderr):
            result = asyncio.run(handler(**request["arguments"]))
        adapter = pydantic.TypeAdapter(inspect.signature(handler, eval_str=True).return_annotation)
        response = {"type": "response", "result": adapter.dump_python(result, mode="json")}
    except mcp.server.mcpserver.exceptions.ToolError as exc:
        response = {"type": "response", "error": str(exc)}
    except Exception:
        logging.exception("MCPワーカーの処理に失敗しました")
        return 1
    send(response)
    return 0


if __name__ == "__main__":
    sys.exit(main())
