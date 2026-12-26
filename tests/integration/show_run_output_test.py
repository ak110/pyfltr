import pathlib

import mcp
import mcp_types
import pytest

import pyfltr.cli.main
import pyfltr.cli.mcp_server
from tests.conftest import seed_archive_run


@pytest.mark.parametrize("reason", ["utf-8", "output.log"])
@pytest.mark.asyncio
async def test_unreadable_output_reports_failed_command_and_recovery(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], reason: str
) -> None:
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(tmp_path))
    run_id = seed_archive_run(
        tmp_path, commands=["mypy", "pytest"], tool_results=[("mypy", 0, "ok", []), ("pytest", 0, "ok", [])]
    )
    log = tmp_path / "runs" / run_id / "tools" / "pytest" / "output.log"
    if reason == "utf-8":
        log.write_bytes(b"\xff")
    else:
        log.unlink()
        log.mkdir()

    assert pyfltr.cli.main.run(["show-run", "latest", "--commands=pytest", "--output", "--output-format=jsonl"]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert all(part in captured.err for part in (run_id, "pytest", reason, "`pyfltr run`"))

    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        result = await client.call_tool("show_run_output", {"run_id": "latest", "commands": ["mypy", "pytest"], "limit": 1})
    assert result.is_error
    assert result.structured_content is None
    error = "".join(item.text for item in result.content if isinstance(item, mcp_types.TextContent))
    assert all(part in error for part in (run_id, "pytest", reason, "`run`ツール"))
