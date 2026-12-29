import io
import json
import logging
import os
import pathlib
import subprocess
import sys

import pytest

import pyfltr.cli.main
import pyfltr.output.logging_
import pyfltr.output.ui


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
        (["grep", "("], "1文字目"),
        (["grep", "a)b(c"], "2文字目"),
        (["grep", "-e", "a(", "-e", "b)", "abc"], "`-e` の1番目のパターンの正規表現に誤りがあります（2文字目）"),
        (["replace", "a)b(c", "x"], "2文字目"),
        (["replace", "abc", "x", "--within", "a)b(c"], "`--within`の正規表現に誤りがあります（2文字目）"),
        (["grep", "abc", "-e", "(?a)(?u)abc"], "`-e` の1番目"),
        (["grep", "abc", "-e", "a{9999999999}"], "`-e` の1番目"),
        (["grep", "(?a)(?u)abc"], "引数 `pattern`"),
        (["replace", "abc", "x", "--within", "(?a)(?u)abc"], "`--within`の正規表現"),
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


class _FullOutput(io.StringIO):
    def write(self, s: str, /) -> int:
        if json.loads(s)["kind"] in ("summary", "replace_history"):
            raise OSError("disk full")
        return super().write(s)


@pytest.mark.parametrize("destination", [".", "sample.txt/nested/result.json", "result.jsonl"])
def test_unsaved_json_guides_next_step(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], destination: str
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "sample.txt"
    target.write_bytes(b"abc\n")
    output_format = "jsonl" if destination.endswith(".jsonl") else "json"
    if output_format == "jsonl":
        monkeypatch.setattr(logging.FileHandler, "_open", lambda self: _FullOutput())

    def run_unsaved(*args: str) -> str:
        assert pyfltr.cli.main.run([*args, f"--output-format={output_format}", f"--output-file={destination}"]) == 1
        captured = capsys.readouterr()
        assert not captured.out
        assert "結果を保存できません" in captured.err and "--output-file" in captured.err
        if output_format == "jsonl":
            assert destination in captured.err and "disk full" in captured.err
            assert "Logging error" not in captured.err and "Traceback" not in captured.err
        assert ("sample.txtはディレクトリではありません" in captured.err) == destination.startswith("sample.txt/")
        return captured.err

    for args in (["grep", "abc", "."], ["replace", "abc", "x", ".", "--dry-run"], ["replace", "none", "x", "."]):
        message = run_unsaved(*args)
        assert "同じコマンドを再実行してください" in message and "実行済み" not in message
        assert target.read_bytes() == b"abc\n"

    message = run_unsaved("replace", "abc", "x", ".")
    assert target.read_bytes() == b"x\n"
    assert "置換は実行済みです（1件" in message and "再実行しないでください" in message
    assert pyfltr.cli.main.run(["replace", "--list-history", "--output-format=json", "--output-file=history.json"]) == 0
    replace_id = json.loads((tmp_path / "history.json").read_text(encoding="utf-8"))["history"][0]["replace_id"]
    assert f"--undo {replace_id}" in message
    assert f"--show-history {replace_id}" in message
    run_unsaved("replace", "--list-history")
    run_unsaved("replace", "--show-history", replace_id)

    message = run_unsaved("replace", "--undo", replace_id)
    assert target.read_bytes() == b"abc\n"
    assert "取り消しは実行済みです（1件のファイルを復元）" in message

    target.write_bytes(b"edited\n")
    message = run_unsaved("replace", "--undo", replace_id)
    assert target.read_bytes() == b"edited\n"
    assert "ファイルは変更していません" in message and "実行済み" not in message


@pytest.mark.parametrize("arguments", [["--output-format=jsonl"], ["--output-format=sarif"], ["--plan"]])
def test_run_unwritable_output(
    tmp_path: pathlib.Path, capfd: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture, arguments: list[str]
) -> None:
    args = ["run", "--commands=typos", "--no-archive", f"--work-dir={tmp_path}", f"--output-file={tmp_path}", *arguments]
    assert pyfltr.cli.main.run(args) == 1
    assert "結果を保存できません" in capfd.readouterr().err + caplog.text


def test_grep_config_error_preserves_output(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_bytes(b"[broken")
    output = tmp_path / "search.jsonl"
    output.write_bytes(b"previous\n")
    assert pyfltr.cli.main.run(["grep", "test", ".", "--output-format=jsonl", f"--output-file={output}"]) == 1
    assert output.read_bytes() == b"previous\n"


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
        assert records[0]["files"] == records[-1]["files_scanned"] == 2
        assert records[-1]["total_matches"] == count


@pytest.mark.parametrize("output_format", ["jsonl", "sarif", "code-quality"])
@pytest.mark.parametrize("interruption", [None, "confirmed", "unconfirmed"])
def test_run_flush_failure(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    output_format: str,
    interruption: pyfltr.output.ui.UIInterruption | None,
) -> None:
    class FlushFailure(io.StringIO):
        def flush(self) -> None:
            if output_format != "jsonl" or json.loads(self.getvalue().splitlines()[-1])["kind"] == "summary":
                raise OSError("disk full")

    monkeypatch.setattr(logging.FileHandler, "_open", lambda self: FlushFailure())
    (tmp_path / "sample.py").touch()
    args = ["run", "--commands=comment-check", "--no-archive", f"--work-dir={tmp_path}", f"--output-format={output_format}"]
    if interruption:
        args.append("--ui")
        monkeypatch.setattr(
            pyfltr.output.ui,
            "run_commands_with_ui",
            lambda *_args, **_kwargs: pyfltr.output.ui.UIExecutionResult([], 130, interruption),
        )
    assert pyfltr.cli.main.run([*args, f"--output-file={tmp_path / 'report'}"]) == (130 if interruption else 1)
    assert "disk full" in caplog.text and "report" in caplog.text
    assert "検査は実行していません" not in caplog.text


def test_replace_header_failure(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Full(io.StringIO):
        def write(self, s: str, /) -> int:
            raise OSError("disk full")

    monkeypatch.setattr(logging.FileHandler, "_open", lambda self: Full())
    target = tmp_path / "sample.txt"
    target.write_bytes(b"abc")
    args = ["replace", "abc", "x", str(target), "--output-format=jsonl", f"--output-file={tmp_path / 'report'}"]
    assert pyfltr.cli.main.run(args) == 1
    assert target.read_bytes() == b"abc"
    message = capsys.readouterr().err
    assert "disk full" in message and "ファイルは変更していません" in message


@pytest.mark.parametrize("output_format", ["json", "jsonl"])
def test_replace_output_overlaps_target(tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str], output_format: str) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(b"abc")
    link = tmp_path / "report"
    link.hardlink_to(target)

    def reject(destination: pathlib.Path, *args: str) -> None:
        with pytest.raises(SystemExit) as error:
            pyfltr.cli.main.run(["replace", *args, f"--output-format={output_format}", f"--output-file={destination}"])
        assert error.value.code == 1
        message = capsys.readouterr().err
        assert str(destination) in message and "--output-file" in message and "別のファイル" in message

    nested = tmp_path / "new" / ".." / target.name
    for destination, source in [(target, target), (link, target), (target, tmp_path), (nested, target)]:
        reject(destination, "abc", "x", str(source))
        assert target.read_bytes() == b"abc"

    assert pyfltr.cli.main.run(["replace", "abc", "x", str(target), "--output-format=json"]) == 0
    replace_id = json.loads(capsys.readouterr().out)["summary"]["replace_id"]
    reject(target, "--undo", replace_id)
    reject(nested, "--undo", replace_id)
    assert target.read_bytes() == b"x"


def test_close_failure_keeps_warning(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    class CloseFailure(io.StringIO):
        def close(self) -> None:
            super().close()
            raise OSError("close failed")

    monkeypatch.setattr(logging.FileHandler, "_open", lambda self: CloseFailure())
    args = ["grep", "abc", str(tmp_path / "absent.txt"), "--output-format=jsonl", f"--output-file={tmp_path / 'report'}"]
    assert pyfltr.cli.main.run(args) == 1
    assert "absent.txt" in caplog.text
