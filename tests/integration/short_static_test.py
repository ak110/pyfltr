import pathlib
import sys

import pytest

import pyfltr.command.execution_slot
import pyfltr.state.archive
from tests.integration import concurrent_runs_helper as helper


@pytest.mark.timeout(105)
def test_short_static_checks_finish_while_both_slots_are_held(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "2")
    log = tmp_path / "intervals.log"
    release = tmp_path / "release"
    first = helper.make_project(tmp_path, "first", log=log, release=release)
    second = helper.make_project(tmp_path, "second", log=log, release=release)
    sample = helper.make_project(
        tmp_path,
        "sample",
        log=log,
        release=None,
        extra_config={"comment-check": True, "exclude": ["ignored.py"]},
        extra_commands={
            "local-format": {
                "type": "formatter",
                "path": sys.executable,
                "args": [
                    "-c",
                    "import pathlib, sys; p = pathlib.Path(sys.argv[1]); "
                    "assert sys.argv[1:] == ['sample.py']; "
                    "p.write_text(p.read_text().replace('value=1', 'value = 1'), encoding='utf-8')",
                ],
                "targets": "*.py",
            },
        },
    )
    path = sample / "sample.py"
    (sample / "ignored.py").write_text("value=1\n", encoding="utf-8")
    path.write_text("value=1\n", encoding="utf-8")
    check = helper.pyfltr_argv("run", commands="local-format,comment-check")
    targets = [path.name, "ignored.py"]
    fast = [*check[:-1], "--short-static=local-format,comment-check", *targets]
    long_check = [*helper.pyfltr_argv("run")[:-1], "--short-static=slot-probe", "sample.txt"]

    with helper.start(helper.pyfltr_argv("run"), first) as a, helper.start(helper.pyfltr_argv("run"), second) as b:
        helper.wait_for(
            lambda: {"first", "second"} <= helper.intervals(log).keys(),
            expected="共有枠を2つとも保持する",
            observed=lambda: helper.describe(log, a, b),
        )
        try:
            with helper.start(fast, sample) as good:
                assert good.wait(timeout=30) == 0, good.stdout + good.stderr
                assert path.read_text(encoding="utf-8") == "value = 1\n"
                assert (sample / "ignored.py").read_text(encoding="utf-8") == "value=1\n"
            path.write_text("value = 1  # 値は1です。\n", encoding="utf-8")
            with helper.start(fast, sample) as invalid:
                assert invalid.wait(timeout=30) == 1, invalid.stdout + invalid.stderr
                assert "sample.py" in invalid.stdout
            with helper.start(long_check, sample) as waiter:
                helper.wait_for(
                    lambda: pyfltr.command.execution_slot.waiter_count() == 1,
                    expected="テスターが共有枠を待つ",
                    observed=lambda: helper.describe(log, waiter),
                )
                assert "sample" not in helper.intervals(log)
                release.touch()
                assert waiter.wait(timeout=30) == 0, waiter.stdout + waiter.stderr
            with helper.start([*check[:-1], *targets], sample) as bad:
                assert bad.wait(timeout=30) == 1, bad.stdout + bad.stderr
                assert "sample.py" in bad.stdout
        finally:
            release.touch()
        assert a.wait(timeout=30) == 0
        assert b.wait(timeout=30) == 0


@pytest.mark.timeout(105)
def test_pytest_waits_after_short_static_stage(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "2")
    log = tmp_path / "intervals.log"
    release = tmp_path / "release"
    first = helper.make_project(tmp_path, "first", log=log, release=release)
    second = helper.make_project(tmp_path, "second", log=log, release=release)
    sample = helper.make_project(
        tmp_path,
        "sample",
        log=log,
        release=None,
        extra_config={
            "comment-check": True,
            "pytest": True,
            "pytest-path": str(pathlib.Path(sys.executable).with_name("pytest" + pathlib.Path(sys.executable).suffix)),
        },
    )
    (sample / "example_test.py").write_text(
        "from pathlib import Path\n\ndef test_observe():\n    Path('pytest-ran').touch()\n",
        encoding="utf-8",
    )
    check = helper.pyfltr_argv("run", commands="comment-check,pytest")

    with helper.start(helper.pyfltr_argv("run"), first) as a, helper.start(helper.pyfltr_argv("run"), second) as b:
        try:
            helper.wait_for(
                lambda: {"first", "second"} <= helper.intervals(log).keys(),
                expected="共有枠を2つとも保持する",
                observed=lambda: helper.describe(log, a, b),
            )
            with helper.start([*check[:-1], "--short-static=comment-check", "example_test.py"], sample) as mixed:
                helper.wait_for(
                    lambda: pyfltr.command.execution_slot.waiter_count() == 1,
                    expected="静的検査が完了してpytestが共有枠を待つ",
                    observed=lambda: mixed.stdout + mixed.stderr,
                )
                run_id = next(str(record["run_id"]) for record in mixed.records() if record["kind"] == "header")
                archive = pyfltr.state.archive.ArchiveStore()
                assert archive.read_tool_meta(run_id, "comment-check")["status"] == "succeeded"
                assert not (sample / "pytest-ran").exists()
                release.touch()
                assert mixed.wait(timeout=30) == 0, mixed.stdout + mixed.stderr
                assert (sample / "pytest-ran").is_file()
        finally:
            release.touch()
        assert a.wait(timeout=30) == 0
        assert b.wait(timeout=30) == 0
