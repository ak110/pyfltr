import os
import pathlib
import subprocess
import sys

import mcp.server.mcpserver.exceptions
import pytest

import pyfltr.cli.main
import pyfltr.cli.mcp_grep_tools


def test_grep_jsonl_closed_pipe(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "many.txt"
    target.write_bytes(b"test abc\n" * 500)
    reader, writer = os.pipe()
    os.close(reader)
    with os.fdopen(writer, "wb") as pipe:
        result = subprocess.run(
            [sys.executable, "-m", "pyfltr", "grep", "test", target.name, "--no-auto-summary", "--output-format=jsonl"],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(pathlib.Path(__file__).resolve().parents[2])},
            stdout=pipe,
            stderr=subprocess.PIPE,
            check=False,
            timeout=30,
        )
    assert not result.stderr
    assert result.returncode == 1


@pytest.mark.parametrize(
    "args,location",
    [
        (["grep", "["], "1文字目"),
        (["grep", "-w", "-x", "abc", "-e", "あ["], "2番目のパターンの2文字目"),
        (["replace", "[", "x"], "1文字目"),
        (["grep", "("], None),
        (["grep", "[["], "1文字目"),
        (["replace", "a{9999999999}", "x"], None),
        (["replace", "abc", "x", "--within", "あ["], "--within"),
    ],
)
def test_invalid_pattern(
    args: list[str], location: str | None, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(b"[abc\n")
    with pytest.raises(SystemExit) as error:
        pyfltr.cli.main.run([*args, str(target)])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "正規表現" in message and "-F" in message
    assert "--from-grep" not in message and "Traceback" not in message
    assert "at position" not in message and "位置" not in message
    if location is None:
        assert "文字目" not in message
    else:
        assert location in message
    assert target.read_bytes() == b"[abc\n"


@pytest.mark.asyncio
async def test_mcp_invalid_pattern(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(b"abc\n")
    with pytest.raises(mcp.server.mcpserver.exceptions.ToolError, match="2番目のパターンの2文字目.*fixed_strings=True"):
        await pyfltr.cli.mcp_grep_tools.tool_grep(patterns=["abc", "あ["], paths=[str(target)])
    with pytest.raises(mcp.server.mcpserver.exceptions.ToolError, match="within.*2文字目.*fixed_strings=True"):
        await pyfltr.cli.mcp_grep_tools.tool_replace(
            pattern="abc", replacement="X", within="あ[", paths=[str(target)], dry_run=False
        )
    assert target.read_bytes() == b"abc\n"
