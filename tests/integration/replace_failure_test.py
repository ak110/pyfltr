import asyncio
import concurrent.futures
import json
import pathlib
import threading
import typing

import mcp.server.mcpserver.exceptions
import pytest

import pyfltr.cli.main
import pyfltr.cli.mcp_grep_tools
import pyfltr.grep_.history
import pyfltr.grep_.operations
import pyfltr.grep_.transaction


@pytest.fixture(autouse=True)
def _workspace(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(tmp_path / "cache"))


def _replace(mode: str, files: list[pathlib.Path], capsys: pytest.CaptureFixture[str]) -> tuple[int, str | None, str]:
    if mode == "cli":
        rc = pyfltr.cli.main.run(
            ["replace", "foo", "bar", "--no-exclude", "--no-gitignore", "--output-format=jsonl", *map(str, files)]
        )
        captured = capsys.readouterr()
        records = [json.loads(line) for line in captured.out.splitlines()]
        summary: dict[str, typing.Any] = next((record for record in records if record["kind"] == "summary"), {})
        return rc, summary.get("replace_id"), captured.err
    try:
        result = asyncio.run(
            pyfltr.cli.mcp_grep_tools.tool_replace(
                "foo", "bar", list(map(str, files)), dry_run=False, no_exclude=True, no_gitignore=True
            )
        )
    except mcp.server.mcpserver.exceptions.ToolError as exc:
        return 1, None, str(exc)
    return result.exit_code, result.replace_id, " ".join(result.warnings)


def _undo(mode: str, replace_id: str, capsys: pytest.CaptureFixture[str], *, force: bool = False) -> tuple[int, str]:
    if mode == "cli":
        rc = pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl", *(["--force"] if force else [])])
        return rc, capsys.readouterr().err
    try:
        result = asyncio.run(pyfltr.cli.mcp_grep_tools.tool_replace_undo(replace_id, force=force))
    except mcp.server.mcpserver.exceptions.ToolError as exc:
        return 1, str(exc)
    return result.exit_code, " ".join(result.warnings)


def _write_original(path: pathlib.Path, data: bytes) -> int:
    with path.open("wb") as stream:
        return stream.write(data)


@pytest.mark.parametrize("mode", ["cli", "mcp"])
def test_replace_over_history_size_limit_preserves_current_undo(
    mode: str, tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\nreplace-history-max-size-bytes = 8\n", encoding="utf-8")
    files = [tmp_path / "a.txt", tmp_path / "b.txt"]
    files[0].write_bytes(b"foo\r\n")
    files[1].write_bytes(b"foo\n")

    rc, replace_id, error = _replace(mode, files, capsys)
    assert rc == 0, error
    assert replace_id is not None
    assert [file.read_bytes() for file in files] == [b"bar\r\n", b"bar\n"]
    rc, error = _undo(mode, replace_id, capsys)
    assert rc == 0, error
    assert [file.read_bytes() for file in files] == [b"foo\r\n", b"foo\n"]

    rc, next_id, error = _replace(mode, files, capsys)
    assert rc == 0, error
    assert next_id is not None and next_id != replace_id
    history = pyfltr.grep_.history.ReplaceHistoryStore().list_replaces()
    assert [entry["replace_id"] for entry in history] == [next_id]


@pytest.mark.parametrize("limit", ["max-entries = 1", "max-size-bytes = 1"])
@pytest.mark.parametrize("first", ["a.txt", "b.txt"])
def test_concurrent_replacements_keep_unfinished_history(
    limit: str, first: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(f"[tool.pyfltr]\nreplace-history-{limit}\n", encoding="utf-8")
    saved = {name: threading.Event() for name in ("a.txt", "b.txt")}
    resume = {name: threading.Event() for name in saved}
    write = pyfltr.grep_.transaction.write_updates

    def pause_after_save(updates: list[pyfltr.grep_.transaction.FileUpdate]) -> None:
        name = updates[0].file.name
        saved[name].set()
        assert resume[name].wait(10)
        write(updates)

    def replace(name: str) -> str:
        request = pyfltr.grep_.operations.ReplaceRequest(
            targets=pyfltr.grep_.operations.TargetRequest([tmp_path / name], no_exclude=True, no_gitignore=True),
            pattern="foo",
            replacement="bar",
        )
        result = pyfltr.grep_.operations.execute_replace(request)
        assert result.exit_code == 0 and result.replace_id is not None
        return result.replace_id

    last = "b.txt" if first == "a.txt" else "a.txt"
    with monkeypatch.context() as patch, concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        patch.setattr(pyfltr.grep_.transaction, "write_updates", pause_after_save)
        jobs = {}
        for name, event in saved.items():
            (tmp_path / name).write_bytes(b"foo\r\n")
            jobs[name] = pool.submit(replace, name)
            assert event.wait(10)
        resume[first].set()
        jobs[first].result(timeout=10)
        resume[last].set()
        last_id = jobs[last].result(timeout=10)

    store = pyfltr.grep_.history.ReplaceHistoryStore()
    assert (tmp_path / last).read_bytes() == b"bar\r\n"
    store.undo_replace(last_id)
    assert (tmp_path / last).read_bytes() == b"foo\r\n"
    next_id = replace(last)
    assert [entry["replace_id"] for entry in store.list_replaces()] == [next_id]


@pytest.mark.parametrize("mode", ["cli", "mcp"])
@pytest.mark.parametrize("failed_name", ["before.bin", "changes.json", "meta.json"])
def test_replace_history_failure_keeps_all_targets(
    mode: str, failed_name: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    files = [tmp_path / "a.txt", tmp_path / "b.txt"]
    for file in files:
        file.write_bytes(b"foo\r\n")

    def _bytes(path: pathlib.Path, data: bytes) -> int:
        if path.name == failed_name:
            raise OSError("保存失敗を注入")
        return _write_original(path, data)

    def _text(path: pathlib.Path, data: str, encoding=None, errors=None, newline=None) -> int:
        if path.name == failed_name:
            raise OSError("保存失敗を注入")
        with path.open("w", encoding=encoding, errors=errors, newline=newline) as stream:
            return stream.write(data)

    monkeypatch.setattr(pathlib.Path, "write_bytes", _bytes)
    monkeypatch.setattr(pathlib.Path, "write_text", _text)
    rc, _, error = _replace(mode, files, capsys)
    assert rc == 1
    assert "対象ファイルは変更していません" in error
    assert [file.read_bytes() for file in files] == [b"foo\r\n", b"foo\r\n"]


@pytest.mark.parametrize("mode", ["cli", "mcp"])
def test_replace_partial_write_reports_file_and_keeps_undo_history(
    mode: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    files = [tmp_path / "a.txt", tmp_path / "b.txt"]
    for file in files:
        file.write_bytes(b"foo\r\n")
    store = pyfltr.grep_.history.ReplaceHistoryStore()

    def _write(path: pathlib.Path, data: bytes) -> int:
        if path.resolve() in files and data == b"bar\r\n":
            entries = store.list_replaces()
            assert len(store.load_replace(entries[0]["replace_id"])["files"]) == 2
        if path.resolve() == files[1] and data == b"bar\r\n":
            _write_original(path, b"b")
            raise OSError("部分書き込み失敗を注入")
        return _write_original(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(pathlib.Path, "write_bytes", _write)
        rc, _, error = _replace(mode, files, capsys)
    assert rc == 1
    assert files[0].read_bytes() == b"foo\r\n"
    entries = store.list_replaces()
    assert len(entries) == 1
    assert entries[0]["replace_id"] in error
    assert files[1].read_bytes() == b"b"
    assert "戻せなかった" in error
    assert files[1].name in error
    assert _undo(mode, entries[0]["replace_id"], capsys, force=True)[0] == 0
    assert [file.read_bytes() for file in files] == [b"foo\r\n", b"foo\r\n"]


@pytest.mark.parametrize("mode", ["cli", "mcp"])
def test_undo_partial_write_reports_file_and_allows_forced_retry(
    mode: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    files = [tmp_path / "a.txt", tmp_path / "b.txt"]
    for file in files:
        file.write_bytes(b"foo\r\n")
    rc, replace_id, _ = _replace(mode, files, capsys)
    assert rc == 0 and replace_id is not None

    def _write(path: pathlib.Path, data: bytes) -> int:
        if path.resolve() == files[1] and data == b"foo\r\n":
            _write_original(path, b"f")
            raise OSError("undoの部分書き込み失敗を注入")
        return _write_original(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(pathlib.Path, "write_bytes", _write)
        rc, error = _undo(mode, replace_id, capsys)
    assert rc == 1 and "戻せなかった" in error
    assert [file.read_bytes() for file in files] == [b"bar\r\n", b"f"]
    assert _undo(mode, replace_id, capsys, force=True)[0] == 0
    assert [file.read_bytes() for file in files] == [b"foo\r\n", b"foo\r\n"]


@pytest.mark.parametrize("mode", ["cli", "mcp"])
def test_replace_keeps_edit_made_while_saving_history(
    mode: str, tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "a.txt"
    target.write_bytes(b"foo\n")
    original_write = pathlib.Path.write_text

    def _edit_then_write(path: pathlib.Path, *args: typing.Any, **kwargs: typing.Any) -> int:
        if path.name == "meta.json":
            target.write_bytes(b"edited foo\n")
        return original_write(path, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "write_text", _edit_then_write)
    rc, _, error = _replace(mode, [target], capsys)
    assert rc == 1
    assert "別の編集が入った" in error
    assert target.read_bytes() == b"edited foo\n"
