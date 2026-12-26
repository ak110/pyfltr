import pathlib
import re

import pytest

import pyfltr.grep_.scanner
import pyfltr.grep_.types
import pyfltr.warnings_


def _scan(
    files: list[pathlib.Path],
    pattern: re.Pattern[str],
    *,
    before_context: int = 0,
    after_context: int = 0,
    max_per_file: int = 0,
    max_total: int = 0,
    encoding: str = "utf-8",
    max_filesize: int | None = None,
    multiline: bool = False,
) -> list[pyfltr.grep_.types.MatchRecord | pyfltr.grep_.types.FileMatchSummary]:
    return list(
        pyfltr.grep_.scanner.scan_files(
            files,
            pattern,
            before_context=before_context,
            after_context=after_context,
            max_per_file=max_per_file,
            max_total=max_total,
            encoding=encoding,
            max_filesize=max_filesize,
            multiline=multiline,
        )
    )


def test_scan_files_basic_match(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "a.py"
    target.write_text("alpha\nbeta foo\ngamma\n", encoding="utf-8")
    pattern = re.compile(r"foo")

    records = _scan([target], pattern)

    assert len(records) == 1
    rec = records[0]
    assert isinstance(rec, pyfltr.grep_.types.MatchRecord)
    assert rec.file == target
    assert rec.line == 2
    assert rec.col == 6
    assert rec.end_col == 9
    assert rec.line_text == "beta foo"
    assert rec.match_text == "foo"


def test_scan_files_before_after_context(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("L1\nL2\nL3 foo\nL4\nL5\n", encoding="utf-8")
    pattern = re.compile(r"foo")

    records = _scan([target], pattern, before_context=2, after_context=1)

    assert len(records) == 1
    rec = records[0]
    assert isinstance(rec, pyfltr.grep_.types.MatchRecord)
    assert rec.before_lines == ["L1", "L2"]
    assert rec.after_lines == ["L4"]


def test_scan_files_context_deduplicates_overlap(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("L1\nfoo1\nL2\nfoo2\nL3\n", encoding="utf-8")
    pattern = re.compile(r"foo\d")

    records = _scan([target], pattern, before_context=2, after_context=1)

    assert len(records) == 2
    first, second = records
    assert isinstance(first, pyfltr.grep_.types.MatchRecord)
    assert isinstance(second, pyfltr.grep_.types.MatchRecord)
    assert first.before_lines == ["L1"]
    assert first.after_lines == ["L2"]
    assert second.before_lines == []


def test_scan_files_per_file_limit(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("foo\nfoo\nfoo\nfoo\n", encoding="utf-8")
    pattern = re.compile(r"foo")

    records = _scan([target], pattern, max_per_file=2)

    assert len(records) == 2


def test_scan_files_total_limit(tmp_path: pathlib.Path) -> None:
    file_a = tmp_path / "a.txt"
    file_a.write_text("foo\nfoo\n", encoding="utf-8")
    file_b = tmp_path / "b.txt"
    file_b.write_text("foo\nfoo\n", encoding="utf-8")
    pattern = re.compile(r"foo")

    records = _scan([file_a, file_b], pattern, max_total=3)

    assert len(records) == 3


def test_scan_files_multiline_mode(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "a.txt"
    target.write_text("alpha\nfoo\nbar\nbeta\n", encoding="utf-8")
    pattern = re.compile(r"foo\nbar", re.DOTALL | re.MULTILINE)

    records = _scan([target], pattern, multiline=True)

    assert len(records) == 1
    rec = records[0]
    assert isinstance(rec, pyfltr.grep_.types.MatchRecord)
    assert rec.line == 2
    assert rec.match_text == "foo\nbar"


@pytest.mark.parametrize("separator", ["\f", "\v", "\x85", "\u2028", "\u2029"])
@pytest.mark.parametrize("multiline", [False, True])
def test_scan_files_special_line_separators(tmp_path: pathlib.Path, separator: str, multiline: bool) -> None:
    target = tmp_path / "a.txt"
    target.write_text(f"a{separator}b\nneedle here\nafter\n", encoding="utf-8")

    records = _scan([target], re.compile("needle"), before_context=1, after_context=1, multiline=multiline)

    assert len(records) == 1
    rec = records[0]
    assert isinstance(rec, pyfltr.grep_.types.MatchRecord)
    assert (rec.line, rec.col, rec.line_text) == (3, 1, "needle here")
    assert (rec.before_lines, rec.after_lines) == (["b"], ["after"])


def test_scan_files_max_filesize_skips_large(tmp_path: pathlib.Path) -> None:
    small = tmp_path / "small.txt"
    small.write_text("foo\n", encoding="utf-8")
    big = tmp_path / "big.txt"
    big.write_text("foo " * 1000, encoding="utf-8")
    pattern = re.compile(r"foo")

    records = _scan([small, big], pattern, max_filesize=10)

    assert len(records) == 1
    rec = records[0]
    assert isinstance(rec, pyfltr.grep_.types.MatchRecord)
    assert rec.file == small


def test_scan_files_decode_error_emits_warning(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "a.bin"
    target.write_bytes(b"\x81")
    pattern = re.compile(r"foo")

    records = _scan([target], pattern, encoding="utf-8")

    assert not records
    warnings = pyfltr.warnings_.collected_warnings()
    assert any(w["source"] == "grep" for w in warnings)


def test_scan_files_falls_back_to_cp932(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "cp932.txt"
    target.write_bytes("日本語 foo\r\n".encode("cp932"))

    records = _scan([target], re.compile(r"foo"), encoding="utf-8")

    assert len(records) == 1
    record = records[0]
    assert isinstance(record, pyfltr.grep_.types.MatchRecord)
    assert record.line == 1
    assert record.col == 5
    assert record.line_text == "日本語 foo"
    assert not pyfltr.warnings_.collected_warnings()


@pytest.mark.parametrize(
    ("text", "before", "after", "expected"),
    [
        ("a\nKEY\nb\n", 0, 0, [(1, 2)]),
        ("L0\nL1\nKEY\nL3\nL4\n", 2, 1, [(0, 4)]),
        ("KEY\nx\nKEY\n", 1, 1, [(0, 3)]),
        ("KEY\nKEY\n", 0, 0, [(0, 2)]),
        ("KEY\nL1\n", 3, 3, [(0, 2)]),
        ("a\nb\nc\n", 1, 1, []),
    ],
)
def test_compute_block_ranges(text: str, before: int, after: int, expected: list[tuple[int, int]]) -> None:
    anchor = re.compile(r"KEY")
    result = pyfltr.grep_.scanner.compute_block_ranges(text, anchor, before_context=before, after_context=after)
    assert result == expected


def test_filter_files_by_type_multiple_types() -> None:
    files = [
        pathlib.Path("a.py"),
        pathlib.Path("b.ts"),
        pathlib.Path("c.tsx"),
        pathlib.Path("d.rs"),
        pathlib.Path("e.txt"),
    ]
    result = pyfltr.grep_.scanner.filter_files_by_type(files, ["python", "ts"])
    assert sorted(str(f) for f in result) == ["a.py", "b.ts", "c.tsx"]


def test_filter_files_by_type_all_nine_kinds() -> None:
    samples: dict[str, list[str]] = {
        "python": ["b.pyi", "a.py"],
        "rust": ["a.rs"],
        "ts": ["a.ts", "a.tsx"],
        "js": ["a.js", "a.jsx", "a.mjs", "a.cjs"],
        "md": ["a.md", "a.markdown"],
        "json": ["a.json"],
        "toml": ["a.toml"],
        "yaml": ["a.yaml", "a.yml"],
        "shell": ["a.sh", "a.bash", "a.zsh"],
    }
    files = [pathlib.Path(name) for names in samples.values() for name in names] + [pathlib.Path("c.txt")]
    for type_name, expected_names in samples.items():
        result = pyfltr.grep_.scanner.filter_files_by_type(files, [type_name])
        assert result == [pathlib.Path(name) for name in expected_names], type_name


def test_filter_files_by_type_unknown_type() -> None:
    files = [pathlib.Path("a.py")]
    result = pyfltr.grep_.scanner.filter_files_by_type(files, ["unknown_lang"])
    assert result == []


def test_filter_files_by_type_empty_types_returns_all() -> None:
    files = [pathlib.Path("a.py"), pathlib.Path("b.txt")]
    result = pyfltr.grep_.scanner.filter_files_by_type(files, [])
    assert result == files


def test_filter_by_globs_basic() -> None:
    files = [
        pathlib.Path("a.py"),
        pathlib.Path("b.txt"),
        pathlib.Path("c.py"),
    ]
    result = pyfltr.grep_.scanner.filter_by_globs(files, ["*.py"])
    assert result == [pathlib.Path("a.py"), pathlib.Path("c.py")]


@pytest.mark.parametrize(
    ("glob", "expected"),
    [
        ("src/**/*.py", {"src/m.py", "src/a/one.py", "src/a/b/two.py"}),
        ("**/*.py", {"top.py", "src/m.py", "src/a/one.py", "src/a/b/two.py"}),
        ("src/**", {"src/m.py", "src/a/one.py", "src/a/b/two.py", "src/a/c.txt"}),
        ("src/**/b/*.py", {"src/a/b/two.py"}),
        ("src/*.py", {"src/m.py"}),
    ],
)
@pytest.mark.parametrize("absolute", [False, True])
def test_filter_by_globs_recursive(tmp_path: pathlib.Path, glob: str, expected: set[str], *, absolute: bool) -> None:
    root = tmp_path if absolute else pathlib.Path()
    files = [root / name for name in ("top.py", "src/m.py", "src/a/one.py", "src/a/b/two.py", "src/a/c.txt")]
    assert set(pyfltr.grep_.scanner.filter_by_globs(files, [glob])) == {root / name for name in expected}
    if absolute:
        rooted = str(root / glob)
        assert set(pyfltr.grep_.scanner.filter_by_globs(files, [rooted])) == {root / name for name in expected}


def test_filter_by_globs_empty_returns_all() -> None:
    files = [pathlib.Path("a.py"), pathlib.Path("b.txt")]
    assert pyfltr.grep_.scanner.filter_by_globs(files, []) == files
