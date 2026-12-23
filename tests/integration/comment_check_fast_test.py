import pathlib

import pytest

import pyfltr.cli.main


@pytest.mark.parametrize(
    ("extra", "source", "expected"),
    [
        ("", "# unexpected comment\nx = 1\n", 1),
        ("", "x = 1\n", 0),
        ("comment-check-fast = false\n", "# unexpected comment\nx = 1\n", 0),
    ],
)
def test_fast_runs_enabled_comment_check(tmp_path: pathlib.Path, extra: str, source: str, expected: int) -> None:
    (tmp_path / "pyproject.toml").write_text(f"[tool.pyfltr]\ncomment-check = true\n{extra}", encoding="utf-8")
    target = tmp_path / "sample.py"
    target.write_text(source, encoding="utf-8")

    rc = pyfltr.cli.main.run(["fast", "--work-dir", str(tmp_path), "--no-archive", "--no-cache", "--no-gitignore", str(target)])

    assert rc == expected
