import pathlib

import pytest

import pyfltr.cli.main
from tests.conftest import seed_archive_run


@pytest.mark.parametrize("reason", ["utf-8", "output.log"])
def test_unreadable_output_reports_failed_command_and_recovery(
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
