import hashlib
import json
import pathlib

import pytest

import pyfltr.cli.main
import pyfltr.cli.replace_subcmd
import pyfltr.grep_.history
import pyfltr.grep_.operations
import pyfltr.grep_.replacer
import pyfltr.grep_.types
import pyfltr.warnings_


@pytest.fixture(autouse=True)
def _isolated_replace_cache(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
) -> pathlib.Path:
    cache_root = tmp_path_factory.mktemp("replace_cache")
    monkeypatch.setenv("PYFLTR_CACHE_DIR", str(cache_root))
    return cache_root


def test_replace_dry_run_does_not_write(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--dry-run", "--output-format=jsonl", str(target)])
    assert rc == 0
    assert target.read_text(encoding="utf-8") == "foo bar\n"
    capsys.readouterr()


@pytest.mark.parametrize("output_format", ["text", "json", "jsonl"])
def test_replace_no_match_has_no_history_id(tmp_path, monkeypatch, capsys, output_format):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "a.txt"
    target.write_text("foo", encoding="utf-8")
    assert pyfltr.cli.main.run(["replace", "absent", "baz", f"--output-format={output_format}", str(target)]) == 0
    output = capsys.readouterr().out
    assert output and "replace_id" not in output
    assert not pyfltr.grep_.history.ReplaceHistoryStore().list_replaces()


def test_replace_writes_and_emits_replace_id(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--output-format=jsonl", str(target)])
    assert rc == 0
    assert target.read_text(encoding="utf-8") == "baz bar\n"

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    summary = lines[-1]
    assert summary["kind"] == "summary"
    assert summary["files_changed"] == 1
    assert summary["total_replacements"] == 1
    assert "replace_id" not in lines[0]
    assert "replace_id" in summary
    assert "guidance" in summary
    assert any("--undo" in g for g in summary["guidance"])


def test_replace_undo_round_trip(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--output-format=jsonl", str(target)])
    assert rc == 0
    assert target.read_text(encoding="utf-8") == "baz bar\n"
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    replace_id = lines[-1]["replace_id"]
    assert pyfltr.cli.main.run(["replace", "--show-history", replace_id, "--output-format=jsonl"]) == 0
    assert replace_id in capsys.readouterr().out

    rc = pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl"])
    assert rc == 0
    assert target.read_text(encoding="utf-8") == "foo bar\n"

    capsys.readouterr()


@pytest.mark.parametrize(
    ("original", "expected", "encoding"),
    [
        (b"foo\r\nkeep\r\n", b"bar\r\nkeep\r\n", "utf-8"),
        (b"foo\r\nkeep\nlast\r", b"bar\r\nkeep\nlast\r", "utf-8"),
        (b"foo\rkeep\r", b"bar\rkeep\r", "utf-8"),
        (b"foo\nkeep", b"bar\nkeep", "utf-8"),
        (b"\xef\xbb\xbffoo\r\n", b"\xef\xbb\xbfbar\r\n", "utf-8-sig"),
        (b"\xef\xbb\xbffoo\r\n", b"\xef\xbb\xbfbar\r\n", "utf-8"),
        (b"\xff\xfe" + "foo\r\n".encode("utf-16-le"), b"\xff\xfe" + "bar\r\n".encode("utf-16-le"), "utf-16"),
        (b"\xfe\xff" + "foo\r\n".encode("utf-16-be"), b"\xfe\xff" + "bar\r\n".encode("utf-16-be"), "utf-16"),
        ("foo 日本語\r\n".encode("cp932"), "bar 日本語\r\n".encode("cp932"), "cp932"),
        (b"foo\x87\x90\r\n", b"bar\x87\x90\r\n", "cp932"),
    ],
)
def test_replace_preserves_bytes_round_trip(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    original: bytes,
    expected: bytes,
    encoding: str,
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--encoding", encoding, "--output-format=jsonl", str(target)]) == 0
    assert target.read_bytes() == expected
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    replace_id = records[-1]["replace_id"]
    change = next(record for record in records if record["kind"] == "file_change")
    assert change["before_bytes_hash"] == hashlib.sha256(original).hexdigest()
    assert change["after_bytes_hash"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert pyfltr.cli.main.run(["replace", "--show-history", replace_id, "--output-format=json"]) == 0
    assert json.loads(capsys.readouterr().out)["files"][0]["after_hash"] == change["after_bytes_hash"]
    assert pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl"]) == 0
    assert target.read_bytes() == original
    undo_records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert not any(record["kind"] == "warning" for record in undo_records)


@pytest.mark.parametrize("within", [[], ["--within", "."]])
@pytest.mark.parametrize(
    ("encoding", "original", "expected", "pattern", "replacement"),
    [
        ("utf-32", b"\xff\xfe\0\0" + "abc".encode("utf-32-le"), b"\xff\xfe\0\0" + "aXc".encode("utf-32-le"), "b", "X"),
        ("utf-32", b"\0\0\xfe\xff" + "abc".encode("utf-32-be"), b"\0\0\xfe\xff" + "aXc".encode("utf-32-be"), "b", "X"),
        ("iso2022_jp", "あbあ".encode("iso2022_jp"), "あXあ".encode("iso2022_jp"), "b", "X"),
        ("iso2022_jp", "あいう".encode("iso2022_jp"), "あXう".encode("iso2022_jp"), "い", "X"),
        ("iso2022_jp", b'\x1b$@$"\x1b(Bb\r\n', b'\x1b$@$"\x1b(BX\r\n', "b", "X"),
        ("utf-7", b"+MEI!", b"+MEI?", "!", "?"),
        ("utf-7", b"+MEI!", b"+MEI-A", "!", "A"),
        ("utf-7", "あいう".encode("utf-7"), "あXう".encode("utf-7"), "い", "X"),
        ("utf-8-sig", "a\ufeffbc".encode("utf-8-sig"), "\ufeffbc".encode("utf-8-sig"), "a", ""),
        (None, "あﾂｩ".encode("cp932"), b"\xc2\xa9", "あ", ""),
        ("cp932", "あﾂｩ".encode("cp932"), b"\xc2\xa9", "あ", ""),
    ],
)
def test_replace_saved_text_matches_preview(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    encoding: str | None,
    original: bytes,
    expected: bytes,
    pattern: str,
    replacement: str,
    within: list[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "sample.txt"
    target.write_bytes(original)
    args = [
        "replace",
        pattern,
        replacement,
        str(target),
        *(["--encoding", encoding] if encoding else []),
        "--show-changes",
        "--output-format=json",
        *within,
    ]
    assert pyfltr.cli.main.run([*args, "--dry-run"]) == 0
    preview = json.loads(capsys.readouterr().out)["changes"][0]["changes"][0]["after_line"]
    assert target.read_bytes() == original
    assert pyfltr.cli.main.run(args) == 0
    assert target.read_bytes() == expected
    assert target.read_bytes().decode(encoding or "cp932").splitlines() == [preview]
    replace_id = json.loads(capsys.readouterr().out)["summary"]["replace_id"]
    assert pyfltr.cli.main.run(["replace", "--undo", replace_id]) == 0
    assert target.read_bytes() == original


@pytest.mark.parametrize("within", [[], ["--within", "."]])
@pytest.mark.parametrize(
    ("encoding", "codec", "content", "pattern", "replacement"),
    [
        ("utf-16", "utf-16-le", "a\ufffebc", "a", ""),
        ("utf-8-sig", "utf-8", "a\ufeffbc", "a", ""),
        ("utf-8", "utf-8", "abc", "^", "\ufeff"),
    ],
)
def test_replace_aborts_all_if_bom_would_change(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    within: list[str],
    encoding: str,
    codec: str,
    content: str,
    pattern: str,
    replacement: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    files = {tmp_path / "a.txt": "abc".encode(codec), tmp_path / "b.txt": content.encode(codec)}
    for path, original in files.items():
        path.write_bytes(original)
    args = ["replace", pattern, replacement, *map(str, files), "--encoding", encoding, *within]
    for options in (["--dry-run"], []):
        assert pyfltr.cli.main.run([*args, *options]) == 1
        assert all(path.read_bytes() == original for path, original in files.items())


def test_replace_within_preserves_bytes_round_trip(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "sample.txt"
    original = b"foo\r\nanchor foo\nfoo\r"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--within", "anchor", "--output-format=jsonl", str(target)]) == 0
    assert target.read_bytes() == b"foo\r\nanchor bar\nfoo\r"
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert pyfltr.cli.main.run(["replace", "--undo", records[-1]["replace_id"], "--output-format=jsonl"]) == 0
    assert target.read_bytes() == original


@pytest.mark.parametrize(
    ("original", "pattern", "expected"),
    [
        (b"keep\r\nfoo\r\nlast\r", "foo\n", b"keep\r\nbar\nlast\r"),
        (b"keep\r\nfoo\rlast\r\n", "foo\n", b"keep\r\nbar\nlast\r\n"),
    ],
)
def test_replace_searches_normalized_newlines(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    original: bytes,
    pattern: str,
    expected: bytes,
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", pattern, "bar\n", "--output-format=jsonl", str(target)]) == 0
    assert target.read_bytes() == expected
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert pyfltr.cli.main.run(["replace", "--undo", records[-1]["replace_id"], "--output-format=jsonl"]) == 0
    assert target.read_bytes() == original


def test_replace_carriage_return_pattern_does_not_match(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(b"foo\r\n")
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", r"\r", "X", "--output-format=jsonl", str(target)]) == 0
    assert target.read_bytes() == b"foo\r\n"
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert records[-1]["files_changed"] == 0


@pytest.mark.parametrize(
    ("original", "pattern", "options", "expected"),
    [
        (b"foo\r\n", "foo.*", [], b"bar\r\n"),
        (b"FOO\r\nkeep\r\n", "foo", ["-i"], b"bar\r\nkeep\r\n"),
        (b"foo\r\nkeep\r\n", "^foo$", ["-U"], b"bar\r\nkeep\r\n"),
        (b"FOO\rkeep\r", "^foo$", ["-U", "-i"], b"bar\rkeep\r"),
        (b"FOO\r\n", "foo", ["-x", "-i"], b"bar\r\n"),
        (b"foo\rkeep\r", "foo", ["-x", "-U"], b"bar\rkeep\r"),
        (b"lead\r\nANCHOR\r\nFOO\r\n", "foo", ["--within", "anchor", "-A", "1", "-i"], b"lead\r\nANCHOR\r\nbar\r\n"),
    ],
)
def test_replace_legacy_regex_option_results(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    original: bytes,
    pattern: str,
    options: list[str],
    expected: bytes,
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", pattern, "bar", *options, "--output-format=jsonl", str(target)]) == 0
    assert target.read_bytes() == expected
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert pyfltr.cli.main.run(["replace", "--undo", records[-1]["replace_id"], "--output-format=jsonl"]) == 0
    assert target.read_bytes() == original


@pytest.mark.parametrize(
    ("pattern", "replacement", "expected"),
    [
        ("foo.bar", "X\nY", b"head\r\nX\nY\rkeep\r\n"),
        ("foo.bar", "X\rY", b"head\r\nX\rY\rkeep\r\n"),
        (r"(foo)(.)(bar)", r"\1X\2\3", b"head\r\nfooX\nbar\rkeep\r\n"),
    ],
)
def test_replace_matched_newline_uses_replacement_representation(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    pattern: str,
    replacement: str,
    expected: bytes,
) -> None:
    target = tmp_path / "sample.txt"
    original = b"head\r\nfoo\r\nbar\rkeep\r\n"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", pattern, replacement, "-U", "--output-format=jsonl", str(target)]) == 0
    assert target.read_bytes() == expected
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert pyfltr.cli.main.run(["replace", "--undo", records[-1]["replace_id"], "--output-format=jsonl"]) == 0
    assert target.read_bytes() == original


def test_replace_json_dry_run_hashes_planned_bytes(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(b"foo\r\nkeep\r\n")
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--dry-run", "--output-format=json", str(target)]) == 0
    change = json.loads(capsys.readouterr().out)["changes"][0]
    assert target.read_bytes() == b"foo\r\nkeep\r\n"
    assert change["before_bytes_hash"] == hashlib.sha256(target.read_bytes()).hexdigest()
    assert change["after_bytes_hash"] == hashlib.sha256(b"bar\r\nkeep\r\n").hexdigest()


def test_replace_public_hashes_keep_logical_text_meaning(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(b"foo\r\nkeep\r\n")
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--output-format=jsonl", str(target)]) == 0
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    change = next(record for record in records if record["kind"] == "file_change")
    assert change["before_hash"] == hashlib.sha256(b"foo\nkeep\n").hexdigest()
    assert change["after_hash"] == hashlib.sha256(b"bar\nkeep\n").hexdigest()


@pytest.mark.parametrize(
    ("original", "pattern", "expected"),
    [
        (b"foo\r\nanchor\r\nfoo\r\nfoo\r", "foo\n", b"foo\r\nanchor\r\nbar\nfoo\r"),
        (b"foo\ranchor\rfoo\rfoo\r\n", "foo\n", b"foo\ranchor\rbar\nfoo\r\n"),
    ],
)
def test_replace_within_searches_normalized_newlines(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    original: bytes,
    pattern: str,
    expected: bytes,
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert (
        pyfltr.cli.main.run(
            ["replace", pattern, "bar\n", "--within", "anchor", "-A", "1", "--output-format=jsonl", str(target)]
        )
        == 0
    )
    assert target.read_bytes() == expected
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert pyfltr.cli.main.run(["replace", "--undo", records[-1]["replace_id"], "--output-format=jsonl"]) == 0
    assert target.read_bytes() == original


@pytest.mark.parametrize(
    ("original", "pattern", "expected"),
    [
        (b"foo\r\nkeep\r\n", "foo", b"bar\r\nkeep\r\n"),
        (b"foo\rkeep\r", "foo", b"bar\rkeep\r"),
        (b"foo\r\nkeep\r\n", "foo.*", b"bar\r\nkeep\r\n"),
        (b"foo\rkeep\r", "foo.*", b"bar\rkeep\r"),
    ],
)
def test_replace_line_regexp_preserves_original_newlines(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    original: bytes,
    pattern: str,
    expected: bytes,
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", pattern, "bar", "-x", "--output-format=jsonl", str(target)]) == 0
    assert target.read_bytes() == expected
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert pyfltr.cli.main.run(["replace", "--undo", records[-1]["replace_id"], "--output-format=jsonl"]) == 0
    assert target.read_bytes() == original


@pytest.mark.parametrize(
    ("original", "expected"),
    [
        (b"foo\r\nanchor\r\nfoo\r\nkeep\r\n", b"foo\r\nanchor\r\nbar\r\nkeep\r\n"),
        (b"foo\ranchor\rfoo\rkeep\r", b"foo\ranchor\rbar\rkeep\r"),
    ],
)
def test_replace_within_line_regexp_preserves_original_newlines(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    original: bytes,
    expected: bytes,
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert (
        pyfltr.cli.main.run(
            ["replace", "foo", "bar", "-x", "--within", "anchor", "-A", "1", "--output-format=jsonl", str(target)]
        )
        == 0
    )
    assert target.read_bytes() == expected
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert pyfltr.cli.main.run(["replace", "--undo", records[-1]["replace_id"], "--output-format=jsonl"]) == 0
    assert target.read_bytes() == original


def test_replace_dry_run_preserves_bytes(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "sample.txt"
    original = b"\xef\xbb\xbffoo\r\n"
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--dry-run", "--output-format=jsonl", str(target)]) == 0
    assert target.read_bytes() == original
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert "replace_id" not in records[-1]


def test_replace_undo_detects_byte_only_edit(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    first = tmp_path / "first.txt"
    second = tmp_path / "second.txt"
    first.write_bytes(b"foo\r\n")
    second.write_bytes(b"foo\r\n")
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--output-format=jsonl", str(first), str(second)]) == 0
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    replace_id = records[-1]["replace_id"]
    first.write_bytes(b"bar\n")
    assert pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl"]) == 1
    assert first.read_bytes() == b"bar\n"
    assert second.read_bytes() == b"bar\r\n"
    capsys.readouterr()
    assert pyfltr.cli.main.run(["replace", "--undo", replace_id, "--force", "--output-format=jsonl"]) == 0
    assert first.read_bytes() == b"foo\r\n"
    assert second.read_bytes() == b"foo\r\n"


def test_replace_legacy_history_warning(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "sample.txt"
    target.write_bytes("bar 日本語\n".encode("cp932"))
    store = pyfltr.grep_.history.ReplaceHistoryStore()
    replace_id = pyfltr.grep_.history.generate_replace_id()
    store.save_replace(
        replace_id,
        command_meta=pyfltr.grep_.types.ReplaceCommandMeta(
            replace_id=replace_id, dry_run=False, fixed_strings=False, pattern="foo", replacement="bar", encoding="cp932"
        ),
        file_changes=[
            {"file": target, "before_content": "foo 日本語\n", "after_hash": pyfltr.grep_.replacer.compute_hash("bar 日本語\n")}
        ],
    )
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", "--list-history", "--output-format=jsonl"]) == 0
    listed = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert any(record.get("replace_id") == replace_id for record in listed)
    assert pyfltr.cli.main.run(["replace", "--show-history", replace_id, "--output-format=jsonl"]) == 0
    shown = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert any(record.get("replace_id") == replace_id for record in shown)
    assert pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl"]) == 0
    assert target.read_text(encoding="cp932") == "foo 日本語\n"
    undone = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert any(record["kind"] == "warning" and "旧形式" in record["msg"] for record in undone)


def test_replace_and_undo_json_warnings(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "a.txt"
    target.write_bytes(b"foo")
    (tmp_path / "broken.bin").write_bytes(b"\x81")
    assert pyfltr.cli.main.run(["replace", "foo", "bar", ".", "--output-format=json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["summary"]["warnings"] == len(result["warnings"]) == 1
    assert set(result["warnings"][0]) == {"source", "msg", "hint"}
    assert "broken.bin" in result["warnings"][0]["msg"]

    target.write_bytes(b"edited")
    assert pyfltr.cli.main.run(["replace", "--undo", result["summary"]["replace_id"], "--output-format=json"]) == 1
    undo = json.loads(capsys.readouterr().out)
    assert "summary" not in undo
    (warning,) = undo["warnings"]
    assert warning["source"] == "replace-undo"
    assert "手動編集" in warning["msg"]
    assert "--force" in warning["hint"]


def test_replace_undo_warns_when_manually_edited(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--output-format=jsonl", str(target)])
    assert rc == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    replace_id = lines[-1]["replace_id"]

    target.write_text("manually edited\n", encoding="utf-8")

    rc = pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl"])
    assert rc == 1
    captured = capsys.readouterr()
    records = [json.loads(line) for line in captured.out.splitlines() if line.strip()]
    warning = next(record for record in records if record["kind"] == "warning")
    assert "手動編集" in warning["msg"]
    assert "--force" in warning["hint"]
    assert "--force" not in captured.err
    assert target.read_text(encoding="utf-8") == "manually edited\n"

    rc = pyfltr.cli.main.run(["replace", "--undo", replace_id, "--force", "--output-format=jsonl"])
    assert rc == 0
    assert target.read_text(encoding="utf-8") == "foo bar\n"
    capsys.readouterr()


@pytest.mark.parametrize(("changed_count", "missing"), [(1, False), (2, False), (2, True)])
def test_undo_identifies_edits_among_skipped_files(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    changed_count: int,
    *,
    missing: bool,
) -> None:
    monkeypatch.chdir(tmp_path)
    paths = ["a/file.txt", "b/file.txt", "c/file.txt", "d/file、name.txt"]
    for name in paths:
        path = pathlib.Path(name)
        path.parent.mkdir()
        path.write_bytes(b"before")
    assert pyfltr.cli.main.run(["replace", "before", "after", "--output-format=jsonl", *paths]) == 0
    replace_id = json.loads(capsys.readouterr().out.splitlines()[-1])["replace_id"]
    changed = paths[-changed_count:]
    for name in changed:
        pathlib.Path(name).write_bytes(b"manual")
    if missing:
        pathlib.Path(paths[0]).unlink()

    assert pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl"]) == 1
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert records[-1]["skipped"] == paths
    assert not records[-1]["restored"]
    warning = next(record for record in records if record["kind"] == "warning")
    message = warning["msg"]
    assert f"{changed_count} 件" in message
    assert "全 4 件" in message
    assert json.dumps(changed, ensure_ascii=False) in message
    assert paths[1] not in message
    assert (paths[0] in message) is missing
    if missing:
        assert "削除した場合" in warning["hint"]
        assert "force" not in warning["hint"]
        assert not pathlib.Path(paths[0]).exists()
    for name in paths[1:] if missing else paths:
        assert pathlib.Path(name).read_bytes() == (b"manual" if name in changed else b"after")


def test_replace_show_changes_emits_before_after(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(
        [
            "replace",
            "foo",
            "baz",
            "--show-changes",
            "--output-format=jsonl",
            str(target),
        ]
    )
    assert rc == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    file_change_records = [line for line in lines if line["kind"] == "file_change"]
    assert len(file_change_records) == 1
    record = file_change_records[0]
    assert record["file"] == target.relative_to(tmp_path).as_posix()
    assert "changes" in record
    assert record["changes"][0]["before_line"] == "foo bar"
    assert record["changes"][0]["after_line"] == "baz bar"


@pytest.mark.parametrize("legacy", [False, True])
def test_replace_from_grep_filters_files(
    legacy: bool,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target_a = tmp_path / "a.txt"
    target_b = tmp_path / "b.txt"
    target_a.write_text("foo\n", encoding="utf-8")
    target_b.write_text("foo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    grep_jsonl = tmp_path / "grep.jsonl"
    rc = pyfltr.cli.main.run(
        ["grep", "foo", "--output-format=jsonl", "--output-file", str(grep_jsonl), str(target_a), str(target_b)]
    )
    assert rc == 0
    capsys.readouterr()
    records = [json.loads(line) for line in grep_jsonl.read_text(encoding="utf-8").splitlines()]
    assert {r["file"] for r in records if r["kind"] == "match"} == {"a.txt", "b.txt"}
    kept = [r for r in records if r.get("file") != "b.txt" and (not legacy or r["kind"] == "match")]
    grep_jsonl.write_text("".join(json.dumps(r) + "\n" for r in kept), encoding="utf-8")

    rc = pyfltr.cli.main.run(
        [
            "replace",
            "foo",
            "baz",
            "--from-grep",
            str(grep_jsonl),
            "--output-format=jsonl",
            str(tmp_path),
        ]
    )
    assert rc == 0
    assert target_a.read_text(encoding="utf-8") == "baz\n"
    assert target_b.read_text(encoding="utf-8") == "foo\n"
    capsys.readouterr()


def test_replace_from_grep_keeps_file_matched_across_line_separator(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo\u2028bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    grep_jsonl = tmp_path / "grep.jsonl"
    common = ["--output-format=jsonl", str(target)]

    assert pyfltr.cli.main.run(["grep", "-U", r"foo\sbar", "--output-file", str(grep_jsonl), *common]) == 0
    assert pyfltr.cli.main.run(["replace", "foo", "baz", "--from-grep", str(grep_jsonl), *common]) == 0

    assert target.read_text(encoding="utf-8") == "baz\u2028bar\n"


@pytest.mark.parametrize(
    "option,legacy",
    [
        ("--auto-summary", False),
        ("-l", False),
        ("-c", False),
        ("--count-matches", False),
        ("--files-without-match", False),
        ("-l", True),
    ],
)
def test_replace_from_grep_rejects_summary_output(
    option: str,
    legacy: bool,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "dense.txt"
    original = "foo\n" * 300
    target.write_text(original, encoding="utf-8")
    sparse = tmp_path / "sparse.txt"
    sparse.write_text("foo\n", encoding="utf-8")
    grep_jsonl = tmp_path / "grep.jsonl"

    expected_exit = 1 if option == "--files-without-match" else 0
    assert pyfltr.cli.main.run(["grep", "foo", option, "--output-format=jsonl", str(target), str(sparse)]) == expected_exit
    output = capsys.readouterr().out
    assert "--from-grep" not in output
    assert json.loads(output.splitlines()[-1])["output_mode"] != "full"
    if legacy:
        output = "\n".join(output.splitlines()[1:-1])
    grep_jsonl.write_text(output, encoding="utf-8")

    with pytest.raises(SystemExit) as exc:
        pyfltr.cli.main.run(["replace", "foo", "baz", "--from-grep", str(grep_jsonl), str(target), str(sparse)])
    assert exc.value.code == 2
    assert "full出力" in capsys.readouterr().err
    assert target.read_text(encoding="utf-8") == original
    assert sparse.read_text(encoding="utf-8") == "foo\n"
    assert not pyfltr.grep_.history.ReplaceHistoryStore().list_replaces()


def test_replace_text_dry_run_summary(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--dry-run", str(target)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "(dry-run)" in out
    assert "1 replacement(s)" in out


def test_replace_list_history_returns_saved_id(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--output-format=jsonl", str(target)])
    assert rc == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    saved_id = lines[-1]["replace_id"]

    rc = pyfltr.cli.main.run(["replace", "--list-history", "--output-format=jsonl"])
    assert rc == 0
    listed = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    listed_ids = [entry.get("replace_id") for entry in listed if entry.get("kind") == "replace_history"]
    assert saved_id in listed_ids


def test_replace_show_history_missing_id_emits_guidance(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    destination = tmp_path / "result.jsonl"
    destination.write_bytes(b"keep")
    rc = pyfltr.cli.main.run(
        ["replace", "--show-history", "NONEXISTENT", "--output-format=jsonl", "--output-file", str(destination)]
    )
    assert destination.read_bytes() == b"keep"
    assert rc == 1
    err = capsys.readouterr().err
    assert "NONEXISTENT" in err
    assert "pyfltr replace --list-history" in err


def test_replace_undo_missing_id_emits_guidance(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "--undo", "NONEXISTENT", "--output-format=jsonl"])
    assert rc == 1
    err = capsys.readouterr().err
    assert "NONEXISTENT" in err
    assert "pyfltr replace --list-history" in err


@pytest.mark.parametrize("mode", ["--undo", "--show-history"])
@pytest.mark.parametrize(
    ("filename", "data"),
    [
        ("meta.json", b"\xff"),
        ("meta.json", b"{"),
        ("meta.json", b"[]"),
        ("meta.json", b"{}"),
        ("changes.json", b"{"),
        ("changes.json", b"{}"),
        ("changes.json", b"[{}]"),
        ("changes.json", b"\xff"),
        ("before.bin", b"\x81"),
        ("before.bin", None),
    ],
)
def test_replace_unreadable_history_reports_directory(
    mode: str,
    filename: str,
    data: bytes | None,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--output-format=jsonl", str(target)])
    assert rc == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    saved_id = lines[-1]["replace_id"]
    history_dir = pyfltr.grep_.history.ReplaceHistoryStore().history_root / saved_id
    path = next(history_dir.rglob(filename))
    if data is None:
        path.unlink()
    else:
        path.write_bytes(data)
    destination = tmp_path / "result.jsonl"
    destination.write_bytes(b"keep")
    rc = pyfltr.cli.main.run(["replace", mode, saved_id, "--output-format=jsonl", "--output-file", str(destination)])
    assert destination.read_bytes() == b"keep"
    assert target.read_text(encoding="utf-8") == "baz bar\n"
    assert rc == 1
    err = capsys.readouterr().err
    assert err.count(str(history_dir)) == 1
    assert "取り消しに使えない" in err


def test_replace_show_history_returns_meta(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--output-format=jsonl", str(target)])
    assert rc == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    saved_id = lines[-1]["replace_id"]

    rc = pyfltr.cli.main.run(["replace", "--show-history", saved_id, "--output-format=jsonl"])
    assert rc == 0
    shown = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    matched = [entry for entry in shown if entry.get("replace_id") == saved_id]
    assert matched
    meta = matched[0]
    assert meta["kind"] == "replace_history"
    assert meta["command"]["pattern"] == "foo"
    assert meta["command"]["replacement"] == "baz"
    assert any(file_entry["file"].endswith("a.txt") for file_entry in meta.get("files", []))


def test_replace_includes_hidden_files(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    hidden = tmp_path / ".hidden.py"
    hidden.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--dry-run", "--output-format=jsonl", str(tmp_path)])
    assert rc == 0
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    file_changes = [line for line in lines if line["kind"] == "file_change"]
    assert any(".hidden.py" in fc["file"] for fc in file_changes)


@pytest.mark.parametrize("output_format", ["jsonl", "json"])
def test_replace_notifies_excluded_explicit_file(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    output_format: str,
) -> None:
    lock = tmp_path / "uv.lock"
    lock.write_text("foo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--dry-run", f"--output-format={output_format}", str(lock)])
    assert rc == 0
    out = capsys.readouterr().out
    if output_format == "jsonl":
        records = [json.loads(line) for line in out.splitlines() if line.strip()]
        summary = records[-1]
        assert summary["warnings"] == len([r for r in records if r["kind"] == "warning"])
    else:
        summary = json.loads(out)["summary"]
    assert summary["fully_excluded_files"] == ["uv.lock"]
    assert summary["files_changed"] == 0
    assert lock.read_text(encoding="utf-8") == "foo\n"


@pytest.mark.parametrize("output_format", ["jsonl", "json"])
def test_replace_notifies_missing_explicit_file(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    output_format: str,
) -> None:
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(
        ["replace", "foo", "baz", "--dry-run", f"--output-format={output_format}", str(tmp_path / "nope.py")]
    )
    assert rc == 0
    out = capsys.readouterr().out
    if output_format == "jsonl":
        records = [json.loads(line) for line in out.splitlines() if line.strip()]
        summary = records[-1]
        assert summary["warnings"] == len([r for r in records if r["kind"] == "warning"])
    else:
        summary = json.loads(out)["summary"]
    assert summary["missing_targets"] == ["nope.py"]


def test_replace_jsonl_summary_omits_warnings_when_none(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo bar\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "baz", "--dry-run", "--output-format=jsonl", "--no-gitignore", str(target)])
    assert rc == 0
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert not [r for r in records if r["kind"] == "warning"]
    assert "warnings" not in records[-1]


def test_replace_within_limits_to_region(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo\nL1\nKEY foo\nL3\nfoo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    rc = pyfltr.cli.main.run(["replace", "foo", "X", str(target), "--within", "KEY", "-C", "1"])

    assert rc == 0
    assert target.read_text(encoding="utf-8") == "foo\nL1\nKEY X\nL3\nfoo\n"


def test_replace_without_within_replaces_whole_file(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo\nfoo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    rc = pyfltr.cli.main.run(["replace", "foo", "X", str(target)])

    assert rc == 0
    assert target.read_text(encoding="utf-8") == "X\nX\n"


def test_replace_within_with_multiline_rejected(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "a.txt"
    target.write_text("KEY foo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc_info:
        pyfltr.cli.main.run(["replace", "foo", "X", str(target), "--within", "KEY", "-U"])
    assert exc_info.value.code == 2


def test_replace_context_without_within_rejected(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    with pytest.raises(SystemExit) as exc_info:
        pyfltr.cli.main.run(["replace", "foo", "X", str(target), "-A", "1"])
    assert exc_info.value.code == 2


def test_replace_within_dry_run_counts_without_write(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    original = "foo\nKEY foo\n"
    target.write_text(original, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    rc = pyfltr.cli.main.run(["replace", "foo", "X", str(target), "--within", "KEY", "--dry-run", "--output-format=json"])

    assert rc == 0
    assert target.read_text(encoding="utf-8") == original
    summary = json.loads(capsys.readouterr().out)["summary"]
    assert summary["total_replacements"] == 1


@pytest.mark.parametrize(
    ("pattern", "region", "lines", "expected"),
    [
        ("^", ["a"], [1], b"Xa\nb\nc"),
        ("^", ["a", "-A", "1"], [1, 2], b"Xa\nXb\nc"),
        ("$", ["c"], [3], b"a\nb\ncX"),
    ],
)
def test_replace_within_zero_width(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    pattern: str,
    region: list[str],
    lines: list[int],
    expected: bytes,
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "sample.txt"
    original = b"a\nb\nc"
    target.write_bytes(original)
    args = ["replace", pattern, "X", str(target), "--within", *region, "--show-changes", "--output-format=json"]
    for options, content in [(["--dry-run"], original), ([], expected)]:
        assert pyfltr.cli.main.run([*args, *options]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["summary"]["total_replacements"] == len(lines)
        assert [change["line"] for change in payload["changes"][0]["changes"]] == lines
        assert target.read_bytes() == content


def test_replace_within_context_expands_region(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo\nfoo\nKEY\nfoo\nfoo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    rc = pyfltr.cli.main.run(["replace", "foo", "X", str(target), "--within", "KEY", "-C", "1"])

    assert rc == 0
    assert target.read_text(encoding="utf-8") == "foo\nX\nKEY\nX\nfoo\n"


def test_replace_within_show_changes_limits_to_region(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo\nKEY foo\nfoo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    rc = pyfltr.cli.main.run(["replace", "foo", "X", str(target), "--within", "KEY", "--show-changes", "--output-format=json"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["changes"][0]["file"] == target.relative_to(tmp_path).as_posix()
    changes = payload["changes"][0]["changes"]
    assert [c["line"] for c in changes] == [2]


def test_replace_undo_json_normalizes_restored_file(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "sub" / "a.txt"
    target.parent.mkdir()
    target.write_text("foo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "X", "--output-format=json", str(target)])
    assert rc == 0
    replace_id = json.loads(capsys.readouterr().out)["summary"]["replace_id"]

    rc = pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=json"])

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["restored"] == [target.relative_to(tmp_path).as_posix()]
    assert payload["skipped"] == []


def test_replace_undo_json_normalizes_skipped_file(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "sub" / "a.txt"
    target.parent.mkdir()
    target.write_text("foo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    rc = pyfltr.cli.main.run(["replace", "foo", "X", "--output-format=json", str(target)])
    assert rc == 0
    replace_id = json.loads(capsys.readouterr().out)["summary"]["replace_id"]
    target.write_text("手動編集\n", encoding="utf-8")

    rc = pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=json"])

    assert rc == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["restored"] == []
    assert payload["skipped"] == [target.relative_to(tmp_path).as_posix()]


def test_replace_within_excludes_match_crossing_region_boundary(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "a.txt"
    target.write_text("a\nKEY o\nb foo\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    rc = pyfltr.cli.main.run(["replace", "o\\nb", "X", str(target), "--within", "KEY"])

    assert rc == 0
    assert target.read_text(encoding="utf-8") == "a\nKEY o\nb foo\n"


def test_replace_within_undo_round_trip(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = tmp_path / "a.txt"
    original = "foo\nKEY foo\n"
    target.write_text(original, encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    rc = pyfltr.cli.main.run(["replace", "foo", "X", str(target), "--within", "KEY", "--output-format=json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    replace_id = payload["summary"]["replace_id"]
    assert target.read_text(encoding="utf-8") == "foo\nKEY X\n"

    rc = pyfltr.cli.main.run(["replace", "--undo", replace_id])
    assert rc == 0
    assert target.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("replacement", [r"\1", r"\g<name>", r"\q"])
@pytest.mark.parametrize("content", ["foo\n", "no match\n"])
def test_replace_rejects_invalid_replacement(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str], replacement: str, content: str
) -> None:
    target = tmp_path / "a.txt"
    target.write_text(content, encoding="utf-8")
    with pytest.raises(SystemExit) as exc_info:
        pyfltr.cli.main.run(["replace", "foo", replacement, str(target)])
    assert exc_info.value.code == 2
    assert "置換式" in capsys.readouterr().err
    assert target.read_text(encoding="utf-8") == content


@pytest.mark.parametrize(
    ("encoding", "replacement"),
    [
        pytest.param("ascii", "日本語", id="unencodable"),
        pytest.param("nosuch", "x", id="unknown"),
        pytest.param("cp932", "\u301c", id="lossy"),
    ],
)
def test_replace_reports_encoding_error(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str], encoding: str, replacement: str
) -> None:
    targets = [tmp_path / "a.txt", tmp_path / "b.txt"]
    for target in targets:
        target.write_text("foo\n", encoding="utf-8")
    assert pyfltr.cli.main.run(["replace", f"--encoding={encoding}", "foo", replacement, *map(str, targets)]) == 1
    error = capsys.readouterr().err
    assert "--encoding" in error and "正規表現" not in error
    assert all(target.read_text(encoding="utf-8") == "foo\n" for target in targets)


@pytest.mark.parametrize(
    ("content", "pattern", "options"),
    [
        ("import a\nimport b\n", "^import", []),
        ("a  \nb\n\nc \n", " +$", []),
        ("a  \n\n\nb\n", r"\s+$", []),
        ("a\nb\n", r"\Aa|\Ab", []),
        ("a\nb\n", r"[^\n]+$", []),
        ("a\u2028b\n", "^b", []),
        ("\ufeffusing b;\nusing c;\n", "^using", []),
        ("\ufeffusing b;\nusing c;\n", "using .*", ["-x"]),
        ("\ufeffusing b;\nusing c;\n", "^using", ["-U"]),
        ("USING q\nusing r\n", r"using\s\S", ["-S"]),
        ("", "^", []),
    ],
)
def test_replace_changes_same_positions_as_grep(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    content: str,
    pattern: str,
    options: list[str],
) -> None:
    target = tmp_path / "sample.txt"
    original = content.encode("utf-8")
    target.write_bytes(original)
    monkeypatch.chdir(tmp_path)

    def run(*args: str) -> list[dict]:
        pyfltr.cli.main.run([*args, *options, "--output-format=jsonl", str(target)])
        return [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]

    matches = [record for record in run("grep", pattern) if record["kind"] == "match"]
    preview = run("replace", pattern, "X", "--dry-run", "--show-changes")
    changes = [change for record in preview if record["kind"] == "file_change" for change in record["changes"]]
    assert [(change["line"], change["col"], change["before_line"]) for change in changes] == [
        (match["line"], match["col"], match["line_text"]) for match in matches
    ]
    assert preview[-1]["total_replacements"] == len(matches)
    assert bool(matches) is bool(content)

    summary = run("replace", pattern, "X")[-1]
    if content:
        assert target.read_bytes().startswith(b"\xef\xbb\xbf") is content.startswith("\ufeff")
        assert pyfltr.cli.main.run(["replace", "--undo", summary["replace_id"]]) == 0
    assert target.read_bytes() == original


@pytest.mark.parametrize("force", [False, True])
def test_replace_undo_from_another_directory(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    force: bool,
) -> None:
    source = tmp_path / "src"
    other = tmp_path / "sub"
    (source / "a").mkdir(parents=True)
    (other / "a").mkdir(parents=True)
    target = source / "a" / "deep.py"
    target.write_bytes(b"foo\r\n")
    monkeypatch.chdir(source)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--output-format=jsonl", "a"]) == 0
    replace_id = json.loads(capsys.readouterr().out.splitlines()[-1])["replace_id"]
    assert target.read_bytes() == b"bar\r\n"

    monkeypatch.chdir(other)
    assert pyfltr.cli.main.run(["replace", "--undo", replace_id, *(["--force"] if force else [])]) == 0

    assert target.read_bytes() == b"foo\r\n"
    assert not list((other / "a").iterdir())


@pytest.mark.parametrize("edited", [False, True])
def test_replace_undo_reports_missing_file_without_force(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *,
    edited: bool,
) -> None:
    source = tmp_path / "src"
    other = tmp_path / "other"
    source.mkdir()
    other.mkdir()
    for name in ("a.txt", "b.txt"):
        (source / name).write_bytes(b"foo\n")
    monkeypatch.chdir(source)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--output-format=jsonl", "a.txt", "b.txt"]) == 0
    replace_id = json.loads(capsys.readouterr().out.splitlines()[-1])["replace_id"]
    meta_path = pyfltr.grep_.history.default_history_root() / replace_id / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    del meta["cwd"]
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    if edited:
        (other / "b.txt").write_bytes(b"edited\n")
    monkeypatch.chdir(other)

    assert pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl"]) == 1

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    warnings = [pyfltr.warnings_.format_warning_text({**r, "message": r["msg"]}) for r in records if r["kind"] == "warning"]
    assert len(warnings) == 1
    assert "見つから" in warnings[0]
    assert "a.txt" in warnings[0]
    assert ("b.txt" in warnings[0]) is not edited
    assert "手動編集" not in warnings[0]
    assert "force" not in warnings[0]
    assert (source / "a.txt").read_bytes() == b"bar\n"


def test_replace_undo_after_deleted_file_is_put_back(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    files = [tmp_path / "a.txt", tmp_path / "b.txt"]
    for path in files:
        path.write_bytes(b"foo\n")
    monkeypatch.chdir(tmp_path)
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--output-format=jsonl", "a.txt", "b.txt"]) == 0
    replace_id = json.loads(capsys.readouterr().out.splitlines()[-1])["replace_id"]
    files[0].unlink()

    assert pyfltr.cli.main.run(["replace", "--undo", replace_id, "--output-format=jsonl"]) == 1
    warning = json.loads(capsys.readouterr().out.splitlines()[0])
    assert "削除した場合" in warning["hint"]
    assert files[1].read_bytes() == b"bar\n"

    files[0].write_bytes(b"bar\n")
    assert pyfltr.cli.main.run(["replace", "--undo", replace_id]) == 0
    assert [path.read_bytes() for path in files] == [b"foo\n", b"foo\n"]


def test_replace_matches_grep_with_cp932_fallback(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    utf8_file = tmp_path / "utf8.txt"
    cp932_match = tmp_path / "cp932_match.cmd"
    cp932_unmatched = tmp_path / "cp932_unmatched.cmd"
    utf8_original = "日本語 foo\n".encode()
    cp932_match_original = b"rem " + "日本語".encode("cp932") + b" foo\x87\x90\r\n"
    cp932_unmatched_original = "日本語のみ\r\n".encode("cp932")
    utf8_file.write_bytes(utf8_original)
    cp932_match.write_bytes(cp932_match_original)
    cp932_unmatched.write_bytes(cp932_unmatched_original)
    monkeypatch.chdir(tmp_path)

    assert pyfltr.cli.main.run(["grep", "foo", "--output-format=jsonl", str(tmp_path)]) == 0
    grep_records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    grep_files = sorted(record["file"] for record in grep_records if record["kind"] == "match")
    assert grep_files == ["cp932_match.cmd", "utf8.txt"]

    assert pyfltr.cli.main.run(["replace", "foo", "bar", "--output-format=jsonl", str(tmp_path)]) == 0
    replace_records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert not any(record["kind"] == "warning" for record in replace_records)
    summary = replace_records[-1]
    assert summary["files_changed"] == 2
    assert summary["total_replacements"] == 2
    assert utf8_file.read_bytes() == "日本語 bar\n".encode()
    assert cp932_match.read_bytes() == b"rem " + "日本語".encode("cp932") + b" bar\x87\x90\r\n"
    assert cp932_unmatched.read_bytes() == cp932_unmatched_original

    assert pyfltr.cli.main.run(["replace", "--undo", summary["replace_id"], "--output-format=jsonl"]) == 0
    assert utf8_file.read_bytes() == utf8_original
    assert cp932_match.read_bytes() == cp932_match_original
    assert cp932_unmatched.read_bytes() == cp932_unmatched_original


def test_replace_aborts_all_when_auto_cp932_cannot_encode_replacement(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    utf8_file = tmp_path / "a_utf8.txt"
    cp932_file = tmp_path / "b_cp932.cmd"
    utf8_original = "日本語 foo\n".encode()
    cp932_original = "日本語 foo\r\n".encode("cp932")
    utf8_file.write_bytes(utf8_original)
    cp932_file.write_bytes(cp932_original)
    monkeypatch.chdir(tmp_path)

    assert pyfltr.cli.main.run(["replace", "foo", "\U0001f680", str(utf8_file), str(cp932_file)]) == 1
    error = capsys.readouterr().err
    assert "cp932" in error
    assert "--encoding" in error
    assert utf8_file.read_bytes() == utf8_original
    assert cp932_file.read_bytes() == cp932_original


@pytest.mark.parametrize("extra_args", [["--dry-run"], [], ["--within", "ANCHOR"]])
def test_replace_skips_undecodable_file_like_grep(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    extra_args: list[str],
) -> None:
    broken = tmp_path / "broken.bin"
    utf8_file = tmp_path / "ok_utf8.txt"
    cp932_file = tmp_path / "ok_cp932.cmd"
    broken.write_bytes(b"\x81")
    utf8_original = "ANCHOR 日本語 foo\n".encode()
    cp932_original = "ANCHOR 日本語 foo\r\n".encode("cp932")
    utf8_file.write_bytes(utf8_original)
    cp932_file.write_bytes(cp932_original)
    monkeypatch.chdir(tmp_path)

    assert pyfltr.cli.main.run(["grep", "foo", "--output-format=jsonl", str(tmp_path)]) == 0
    capsys.readouterr()

    assert pyfltr.cli.main.run(["replace", "foo", "bar", *extra_args, "--output-format=jsonl", str(tmp_path)]) == 0
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    warnings = [record for record in records if record["kind"] == "warning"]
    assert len(warnings) == 1
    assert "broken.bin" in warnings[0]["msg"]
    summary = records[-1]
    assert summary["files_changed"] == 2
    assert summary["total_replacements"] == 2
    if "--dry-run" in extra_args:
        assert utf8_file.read_bytes() == utf8_original
        assert cp932_file.read_bytes() == cp932_original
    else:
        assert utf8_file.read_bytes() == "ANCHOR 日本語 bar\n".encode()
        assert cp932_file.read_bytes() == "ANCHOR 日本語 bar\r\n".encode("cp932")


@pytest.mark.parametrize(
    "options",
    [
        ["--undo", "ID", "--dry-run"],
        ["--undo", "ID", "--list-history"],
        ["--undo", "ID", "--show-history", "ID"],
        ["--list-history", "--show-history", "ID"],
        ["--list-history", "--dry-run"],
        ["--show-history", "ID", "-F"],
        ["--undo", "ID", "bar"],
        ["--list-history", "foo"],
        ["--undo", "ID", "--encoding", "utf-8"],
        ["--show-history", "ID", "-A", "0"],
        ["--list-history", "--force"],
        ["--undo", "ID", "--no-gitignore"],
        ["--undo", "ID", "--exclude-file=test.txt"],
        ["--undo", "ID", "--glob=*.py"],
        ["--undo", "ID", "--from-grep=matches"],
    ],
)
def test_replace_rejects_conflicting_modes(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], options: list[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "test.txt"
    target.write_bytes(b"foo")
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "test.txt", "--output-format=jsonl"]) == 0
    saved_id = json.loads(capsys.readouterr().out.splitlines()[-1])["replace_id"]
    with pytest.raises(SystemExit) as exc:
        pyfltr.cli.main.run(["replace", *(saved_id if option == "ID" else option for option in options)])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert ("--force" if "--force" in options else options[0]) in err
    if "--undo" in options and not {"--list-history", "--show-history"}.intersection(options):
        assert f"pyfltr replace --show-history {saved_id}" in err
        assert "外してください" not in err
    assert target.read_bytes() == b"bar"


@pytest.mark.parametrize("output_format", ["text", "json", "jsonl"])
def test_replace_history_output(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], output_format: str
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "test.txt").write_bytes(b"foo")
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "test.txt", "--output-format=jsonl"]) == 0
    saved_id = json.loads(capsys.readouterr().out.splitlines()[-1])["replace_id"]
    for mode in (["--list-history"], ["--show-history", saved_id]):
        args = ["replace", *mode, f"--output-format={output_format}"]
        assert pyfltr.cli.main.run(args) == 0
        stdout = capsys.readouterr().out
        assert saved_id in stdout
        if output_format != "text":
            dest = tmp_path / "history"
            dest.write_bytes(b"old")
            assert pyfltr.cli.main.run([*args, "--output-file", str(dest)]) == 0
            assert json.loads(dest.read_text(encoding="utf-8")) == json.loads(stdout)


@pytest.mark.parametrize("damage", ["number", "empty", "relative", "pattern", "record", "before"])
def test_replace_rejects_damaged_history_before_output_or_restore(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], damage: str
) -> None:
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "a.txt"
    target.write_bytes(b"foo")
    assert pyfltr.cli.main.run(["replace", "foo", "bar", "a.txt", "--output-format=jsonl"]) == 0
    saved_id = json.loads(capsys.readouterr().out.splitlines()[-1])["replace_id"]
    root = pyfltr.grep_.history.default_history_root() / saved_id
    path = next(root.rglob("changes.json")) if damage == "record" else root / "meta.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    if damage == "before":
        data["command"]["encoding"] = "utf-7"
        next(root.rglob("before.bin")).write_bytes(b"+2AA-")
    elif damage == "record":
        data[0]["before_text"] = "\ud800"
    elif damage == "pattern":
        data["command"]["pattern"] = "\ud800"
    else:
        data["cwd"] = {"number": 123, "empty": "", "relative": "."}[damage]
    path.write_text(json.dumps(data), encoding="utf-8")
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.chdir(other)
    second = other / target.name
    second.write_bytes(b"bar")
    output = other / "result"
    output.write_bytes(b"keep")
    for options in (["--show-history", saved_id], ["--undo", saved_id], ["--undo", saved_id, "--force"]):
        assert pyfltr.cli.main.run(["replace", *options, "--output-format=jsonl", "--output-file", str(output)]) == 1
        err = capsys.readouterr().err
        assert ("UTF-8" if damage in {"pattern", "record", "before"} else "cwd") in err
        assert "確認してください" in err
        assert output.read_bytes() == b"keep"
        assert target.read_bytes() == second.read_bytes() == b"bar"
    assert pyfltr.cli.main.run(["replace", "--list-history", "--output-format=jsonl"]) == 0
    assert "Traceback" not in capsys.readouterr().err
