import io
import json
import os
import pathlib
import subprocess
import sys

import mcp.server.mcpserver.exceptions
import pytest

import pyfltr.cli.main
import pyfltr.cli.mcp_grep_tools
import pyfltr.output.logging_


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
        (["grep", "-w", "-x", "abc", "-e", "あ["], "`-e` の1番目のパターンの正規表現に誤りがあります（2文字目）"),
        (["grep", "-e", "あ[", "abc"], "`-e` の1番目"),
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
        pyfltr.cli.main.run([*args, str(target), "--output-format=jsonl", f"--output-file={target}"])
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
    with pytest.raises(mcp.server.mcpserver.exceptions.ToolError, match="patterns の1番目.*2文字目.*fixed_strings=True"):
        await pyfltr.cli.mcp_grep_tools.tool_grep(pattern="abc", patterns=["あ["], paths=[str(target)])
    with pytest.raises(mcp.server.mcpserver.exceptions.ToolError, match="within.*2文字目.*fixed_strings=True"):
        await pyfltr.cli.mcp_grep_tools.tool_replace(
            pattern="abc", replacement="X", within="あ[", paths=[str(target)], dry_run=False
        )
    assert target.read_bytes() == b"abc\n"


def test_grep_pipe_closed_after_warning(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class ReaderStopsAfterWarning(io.StringIO):
        def write(self, s: str, /) -> int:
            if json.loads(s)["kind"] == "summary":
                raise BrokenPipeError
            return super().write(s)

    output = ReaderStopsAfterWarning()
    monkeypatch.setattr(sys, "stdout", output)
    with pytest.raises(pyfltr.output.logging_.OutputPipeClosed):
        pyfltr.cli.main.run(["grep", "foo", "--output-format=jsonl", str(tmp_path / "missing.py")])
    warning = json.loads(output.getvalue().splitlines()[-1])
    assert warning["kind"] == "warning"
    assert warning["msg"] not in caplog.text


def test_replace_unwritable_output(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(b"abc\n")
    with pytest.raises(SystemExit) as error:
        pyfltr.cli.main.run(["replace", "abc", "x", str(target), "--output-format=jsonl", f"--output-file={tmp_path}"])
    assert error.value.code == 1
    assert target.read_bytes() == b"abc\n"


def test_grep_reuses_jsonl_destination(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "many.txt"
    output = tmp_path / "search.jsonl"
    args = ["grep", "test", ".", "--no-auto-summary", "--output-format=jsonl", f"--output-file={output}"]
    for count in (500, 500, 0):
        target.write_bytes(b"test abc\n" * count + b"abc\n")
        assert pyfltr.cli.main.run(args) == (0 if count else 1)
        records = [json.loads(line) for line in output.read_bytes().splitlines()]
        assert [record["kind"] for record in records] == ["header", *(["match"] * count), "summary"]
        assert records[-1]["total_matches"] == count
