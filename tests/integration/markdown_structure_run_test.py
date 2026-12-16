import json
import pathlib
import shlex
import subprocess
import sys

_DOCUMENT = "# 見出し\n\n一文目である。二文目である。\n\n説明（補足（内側））を書く。\n"


def _run(tmp_path: pathlib.Path, *extra: str, targets: tuple[str, ...] = ("doc.md",)) -> tuple[int, list[dict]]:
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyfltr",
            "run",
            "--work-dir",
            str(tmp_path),
            "--commands=markdown-structure",
            "--no-quiet",
            "--output-format=jsonl",
            *extra,
            *targets,
        ],
        capture_output=True,
        encoding="utf-8",
        errors="backslashreplace",
        check=False,
        timeout=60,
        cwd=tmp_path,
    )
    return proc.returncode, [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]


def _project(tmp_path: pathlib.Path, *, enabled: bool) -> pathlib.Path:
    settings = "[tool.pyfltr]\nrespect-gitignore = false\n" + ("markdown-structure = true\n" if enabled else "")
    (tmp_path / "pyproject.toml").write_text(settings, encoding="utf-8")
    (tmp_path / "doc.md").write_text(_DOCUMENT, encoding="utf-8")
    return tmp_path


def _messages(records: list[dict]) -> list[tuple[int, str]]:
    return [
        (message["line"], message["msg"])
        for record in records
        if record.get("kind") == "diagnostic" and record.get("command") == "markdown-structure"
        for message in record["messages"]
    ]


def test_enabled_check_reports_both_violations(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, enabled=True)
    returncode, records = _run(tmp_path, "--no-fix")
    assert returncode == 1
    lines = [line for line, _ in _messages(records)]
    assert lines == [3, 5]
    assert (tmp_path / "doc.md").read_text(encoding="utf-8") == _DOCUMENT


def _summary(records: list[dict]) -> dict:
    return next(record for record in records if record.get("kind") == "summary")


def test_fix_stage_resolves_sentence_break_and_keeps_nested_parentheses(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, enabled=True)
    returncode, records = _run(tmp_path)
    assert returncode == 1
    assert (tmp_path / "doc.md").read_text(encoding="utf-8") == (
        "# 見出し\n\n一文目である。\n二文目である。\n\n説明（補足（内側））を書く。\n"
    )
    messages = _messages(records)
    assert len(messages) == 1
    assert "入れ子" in messages[0][1]
    assert _summary(records).get("applied_fixes") == ["doc.md"]


def test_fix_stage_reports_formatted_and_applied_fixes_in_summary(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, enabled=True)
    (tmp_path / "doc.md").write_text("# 見出し\n\n一文目である。二文目である。\n", encoding="utf-8")
    returncode, records = _run(tmp_path)
    assert returncode == 0
    assert (tmp_path / "doc.md").read_text(encoding="utf-8") == "# 見出し\n\n一文目である。\n二文目である。\n"
    summary = _summary(records)
    assert summary["commands_summary"]["no_issues"]["formatted"] == 1
    assert summary["applied_fixes"] == ["doc.md"]


def test_disabled_fix_args_leaves_file_unchanged_and_reports_non_autofix_message(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nmarkdown-structure = true\nmarkdown-structure-fix-args = []\n",
        encoding="utf-8",
    )
    original = "# 見出し\n\n一文目である。二文目である。\n"
    (tmp_path / "doc.md").write_text(original, encoding="utf-8")
    returncode, records = _run(tmp_path)
    assert returncode == 1
    assert (tmp_path / "doc.md").read_text(encoding="utf-8") == original
    messages = _messages(records)
    assert len(messages) == 1
    assert "自動修正は無効" in messages[0][1]
    assert "--fix付きで実行するか手動で改行する" in messages[0][1]
    assert "自動修正の対象" not in messages[0][1]
    assert "applied_fixes" not in _summary(records)


def test_ruff_check_fix_stage_reports_formatted_and_applied_fixes_in_summary(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\nruff-check = true\n",
        encoding="utf-8",
    )
    (tmp_path / "sample.py").write_text("import os\nx = 1\n", encoding="utf-8")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "pyfltr",
            "run",
            "--work-dir",
            str(tmp_path),
            "--commands=ruff-check",
            "--no-quiet",
            "--output-format=jsonl",
            "sample.py",
        ],
        capture_output=True,
        encoding="utf-8",
        errors="backslashreplace",
        check=False,
        timeout=60,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    records = [json.loads(line) for line in proc.stdout.splitlines() if line.startswith("{")]
    assert (tmp_path / "sample.py").read_text(encoding="utf-8") == "x = 1\n"
    summary = _summary(records)
    assert summary["commands_summary"]["no_issues"]["formatted"] == 1
    assert summary["applied_fixes"] == ["sample.py"]


def test_disabled_check_does_not_report(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, enabled=False)
    returncode, records = _run(tmp_path)
    assert returncode == 0
    assert not _messages(records)
    assert (tmp_path / "doc.md").read_text(encoding="utf-8") == _DOCUMENT


def test_unreadable_file_is_reported_and_retried_with_other_failures(tmp_path: pathlib.Path) -> None:
    _project(tmp_path, enabled=True)
    (tmp_path / "bad.md").write_bytes(b"\xff")
    returncode, records = _run(tmp_path, "--no-fix", targets=("bad.md", "doc.md"))
    assert returncode == 1
    files = {
        record["file"]
        for record in records
        if record.get("kind") == "diagnostic" and record.get("command") == "markdown-structure"
    }
    assert files == {"bad.md", "doc.md"}
    (command,) = [
        record for record in records if record.get("kind") == "command" and record.get("command") == "markdown-structure"
    ]
    retry_targets = {pathlib.Path(arg).name for arg in shlex.split(command["retry_command"])[-2:]}
    assert retry_targets == {"bad.md", "doc.md"}
