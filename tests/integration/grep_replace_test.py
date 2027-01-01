import json
import pathlib

import pytest

import pyfltr.cli.main


@pytest.mark.parametrize(
    ("pattern", "positions"),
    [
        (r"\A", [("src/__init__.py", 1, 1), ("src/a.py", 1, 1)]),
        ("^", [("src/__init__.py", 1, 1), ("src/a.py", 1, 1), ("src/a.py", 2, 1)]),
        ("TODO", [("src/a.py", 1, 1)]),
    ],
)
def test_multiline_grep_and_replace_positions(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    pattern: str,
    positions: list[tuple[str, int, int]],
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src").mkdir()
    (tmp_path / "src/__init__.py").touch()
    (tmp_path / "src/a.py").write_bytes(b"TODO\n")
    output = tmp_path / "matches.jsonl"
    args = ["-U", pattern]
    assert pyfltr.cli.main.run(["grep", *args, "src/", "--output-format=jsonl", f"--output-file={output}"]) == 0
    records = [json.loads(line) for line in output.read_bytes().splitlines()]
    assert sorted((r["file"], r["line"], r["col"]) for r in records if r["kind"] == "match") == positions

    for selection in ([], ["--from-grep", str(output)]):
        preview = ["replace", *args, "# notice", "src/", "--dry-run", "--show-changes", "--output-format=json"]
        assert pyfltr.cli.main.run([*preview, *selection]) == 0
        changes = json.loads(capsys.readouterr().out)["changes"]
        assert sorted((f["file"], c["line"], c["col"]) for f in changes for c in f["changes"]) == positions
