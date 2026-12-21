import collections.abc
import contextlib
import functools
import inspect
import json
import subprocess
import sys
import typing

import anyio
import mcp.server.mcpserver
import psutil
import pydantic

import pyfltr.cli.run_storage
import pyfltr.state.archive

_CONTEXT_PARAMETER = "mcp_context"
"""進捗を送るツールへSDKが`Context`を注入する引数名。SDKが入力スキーマから除くため公開されない。 pyfltr: allow-comment"""


def isolate_tool(
    handler: collections.abc.Callable[..., collections.abc.Awaitable[typing.Any]],
    raise_error: collections.abc.Callable[[str], typing.Never],
    *,
    report_progress: bool = False,
) -> collections.abc.Callable[..., collections.abc.Awaitable[typing.Any]]:
    """ツールをworkerの子プロセスで動かす関数へ包む。 pyfltr: allow-comment

    `report_progress`がTrueなら、workerが送る進捗を`Context.report_progress`でクライアントへ中継する。
    SDKは型注釈で`Context`の引数を見つけて注入し、入力スキーマから除くため、公開する引数一覧は変わらない。
    """
    signature = inspect.signature(handler, eval_str=True)
    adapter = pydantic.TypeAdapter(signature.return_annotation)
    name = typing.cast(typing.Any, handler).__name__

    @functools.wraps(handler)
    async def isolated(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        context: mcp.server.mcpserver.Context | None = kwargs.pop(_CONTEXT_PARAMETER, None)
        arguments = signature.bind(*args, **kwargs).arguments
        on_progress = context.report_progress if context is not None else None
        response = await _call_worker(name, dict(arguments), on_progress=on_progress)
        if "error" in response:
            raise_error(str(response["error"]))
        return adapter.validate_python(response["result"])

    published = signature
    annotations = {parameter.name: parameter.annotation for parameter in signature.parameters.values()}
    annotations["return"] = signature.return_annotation
    if report_progress:
        published = signature.replace(
            parameters=[
                *signature.parameters.values(),
                inspect.Parameter(
                    _CONTEXT_PARAMETER,
                    inspect.Parameter.KEYWORD_ONLY,
                    default=None,
                    annotation=mcp.server.mcpserver.Context | None,
                ),
            ]
        )
        annotations[_CONTEXT_PARAMETER] = mcp.server.mcpserver.Context | None
    isolated.__dict__["__signature__"] = published
    # SDKは`typing.get_type_hints`で`Context`の引数を探すため、署名と同じ注釈を持たせる。 pyfltr: allow-comment
    isolated.__annotations__ = annotations
    return isolated


async def _call_worker(
    name: str,
    arguments: dict[str, typing.Any],
    *,
    on_progress: collections.abc.Callable[[float, float | None, str | None], collections.abc.Awaitable[None]] | None = None,
) -> dict[str, typing.Any]:
    await anyio.lowlevel.checkpoint()
    run_id = pyfltr.state.archive.generate_run_id() if name == "tool_run" else None
    process: anyio.abc.Process | None = None
    with anyio.CancelScope(shield=True):
        process = await anyio.open_process(
            [sys.executable, "-I", "-m", "pyfltr.cli.mcp_worker", name],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=None,
        )
    assert process is not None
    cancelled = False
    try:
        assert process.stdin is not None and process.stdout is not None
        request = {"arguments": arguments, "run_id": run_id}
        await process.stdin.send(json.dumps(request, ensure_ascii=False).encode("utf-8"))
        await process.stdin.aclose()
        response: dict[str, typing.Any] | None = None
        pending = bytearray()
        async for part in process.stdout:
            pending += part
            if b"\n" not in part:
                continue
            *lines, rest = bytes(pending).split(b"\n")
            pending = bytearray(rest)
            for line in lines:
                if not line.strip():
                    continue
                message = json.loads(line)
                if message.get("type") != "progress":
                    response = message
                elif on_progress is not None:
                    await on_progress(message["progress"], message["total"], message["message"])
        returncode = await process.wait()
        if returncode != 0:
            return {
                "error": (
                    f"MCP処理の実行に失敗しました（終了コード {returncode}）。同じ引数で再実行し、"
                    "再発する場合はツール名・引数・この終了コードをMCPサーバーの管理者へ報告してください。"
                )
            }
        if pending.strip():
            response = json.loads(bytes(pending))
        if response is None:
            return {
                "error": (
                    "MCP処理の結果を受け取れませんでした。同じ引数で再実行し、"
                    "再発する場合はツール名・引数をMCPサーバーの管理者へ報告してください。"
                )
            }
        return response
    except anyio.get_cancelled_exc_class():
        cancelled = True
        raise
    finally:
        with anyio.CancelScope(shield=True):
            recovered = False
            try:
                if process.returncode is None:
                    recovered = await anyio.to_thread.run_sync(_stop_worker, process.pid)
            finally:
                await process.aclose()
            if cancelled and recovered and process.returncode is not None and run_id is not None:
                pyfltr.cli.run_storage.interrupt_archive(pyfltr.state.archive.ArchiveStore(), run_id, "mcp_cancelled")


def _stop_worker(pid: int) -> bool:
    try:
        parent = psutil.Process(pid)
        children = parent.children(recursive=True)
    except psutil.NoSuchProcess:
        return False
    targets = [parent, *reversed(children)]
    for target in targets:
        with contextlib.suppress(psutil.NoSuchProcess):
            target.terminate()
    _, alive = psutil.wait_procs(targets, timeout=5)
    for target in alive:
        with contextlib.suppress(psutil.NoSuchProcess):
            target.kill()
    _, remaining = psutil.wait_procs(alive, timeout=5)
    for target in remaining:
        with contextlib.suppress(psutil.NoSuchProcess):
            if target.status() != psutil.STATUS_ZOMBIE:
                return False
    return True
