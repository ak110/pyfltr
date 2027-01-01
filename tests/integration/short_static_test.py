import functools
import os
import pathlib
import sys

import pytest

import pyfltr.command.execution_slot
import pyfltr.state.archive
from tests.integration import concurrent_runs_helper as helper


def _write_executable_stub(directory: pathlib.Path, name: str, body: str) -> pathlib.Path:
    script = directory / f"{name}_stub.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        launcher = directory / f"{name}.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return launcher
    launcher = directory / name
    launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
    launcher.chmod(0o755)
    return launcher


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
                "short-static": True,
            },
            "no-filename-short": {
                "type": "linter",
                "path": sys.executable,
                "args": ["-c", "import pathlib; pathlib.Path('no-filename-ran').touch()"],
                "targets": "*.py",
                "pass-filenames": False,
                "short-static": True,
            },
        },
    )
    path = sample / "sample.py"
    (sample / "ignored.py").write_text("value=1\n", encoding="utf-8")
    path.write_text("value=1\n", encoding="utf-8")
    check = helper.pyfltr_argv("run", commands="local-format,comment-check,no-filename-short")
    targets = [path.name, "ignored.py"]
    auto_fast = [*check[:-1], *targets]
    compat_fast = [*check[:-1], "--short-static=local-format,comment-check", *targets]
    long_check = [*helper.pyfltr_argv("run")[:-1], "sample.txt"]

    with helper.start(helper.pyfltr_argv("run"), first) as a, helper.start(helper.pyfltr_argv("run"), second) as b:
        helper.wait_for(
            lambda: {"first", "second"} <= helper.intervals(log).keys(),
            expected="共有枠を2つとも保持する",
            observed=lambda: helper.describe(log, a, b),
        )
        try:
            with helper.start(auto_fast, sample) as good:
                assert good.wait(timeout=30) == 0, good.stdout + good.stderr
                assert path.read_text(encoding="utf-8") == "value = 1\n"
                assert (sample / "ignored.py").read_text(encoding="utf-8") == "value=1\n"
                assert (sample / "no-filename-ran").is_file()
            path.write_text("value = 1  # 値は1です。\n", encoding="utf-8")
            with helper.start(compat_fast, sample) as invalid:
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
        finally:
            release.touch()
        assert a.wait(timeout=30) == 0
        assert b.wait(timeout=30) == 0


@pytest.mark.timeout(105)
def test_pytest_waits_after_short_static_stage_without_flag(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
            with helper.start([*check[:-1], "example_test.py"], sample) as mixed:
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


@pytest.mark.timeout(105)
def test_short_static_runs_fast_automatically_and_waits_when_out_of_scope(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(pyfltr.command.execution_slot.SLOTS_ENV, "2")
    log = tmp_path / "intervals.log"
    release = tmp_path / "release"
    first = helper.make_project(tmp_path, "first", log=log, release=release)
    second = helper.make_project(tmp_path, "second", log=log, release=release)
    bin_dir = tmp_path / "stubs"
    bin_dir.mkdir()
    textlint_stub = _write_executable_stub(
        bin_dir,
        "textlint",
        "import json, pathlib, sys\n"
        "files = [arg for arg in sys.argv[1:] if arg.endswith('.md')]\n"
        "results = []\n"
        "failed = False\n"
        "for name in files:\n"
        "    text = pathlib.Path(name).read_text(encoding='utf-8')\n"
        "    messages = []\n"
        "    if 'NG' in text:\n"
        "        failed = True\n"
        "        messages.append({'line': 1, 'column': 1, 'ruleId': 'test-rule', 'message': 'NG detected'})\n"
        "    results.append({'filePath': name, 'messages': messages})\n"
        "print(json.dumps(results))\n"
        "sys.exit(1 if failed else 0)\n",
    )
    markdownlint_stub = _write_executable_stub(
        bin_dir,
        "markdownlint-cli2",
        "import pathlib, sys\n"
        "files = [arg for arg in sys.argv[1:] if arg.endswith('.md')]\n"
        "failed = False\n"
        "for name in files:\n"
        "    text = pathlib.Path(name).read_text(encoding='utf-8')\n"
        "    if 'NG' in text:\n"
        "        failed = True\n"
        "        print(f'{name}:1:1 MD001/heading-increment NG heading')\n"
        "sys.exit(1 if failed else 0)\n",
    )
    sample = helper.make_project(
        tmp_path,
        "sample",
        log=log,
        release=None,
        extra_config={
            "textlint": True,
            "prek": True,
            "textlint-path": str(textlint_stub),
            "markdownlint": True,
            "markdownlint-path": str(markdownlint_stub),
        },
    )
    (sample / ".pre-commit-config.yaml").write_text("repos: []\n", encoding="utf-8")
    docs = [sample / f"doc{i}.md" for i in range(9)]
    for index, doc in enumerate(docs):
        doc.write_text("# NG\n" if index == 0 else "# ok\n", encoding="utf-8")

    fast_argv = [
        sys.executable,
        "-m",
        "pyfltr",
        "fast",
        "--output-format=jsonl",
        "--no-quiet",
        "--no-ui",
        "--no-fix",
        "--no-always-targets",
        "--no-cache",
        "doc0.md",
    ]
    base_argv = [
        *helper.pyfltr_argv("run", commands="textlint,markdownlint")[:-1],
        "--no-fix",
        "--no-always-targets",
        "--no-cache",
    ]
    nine_files_argv = [*base_argv, *(doc.name for doc in docs)]
    dir_argv = [*base_argv, "."]

    def _diagnostics(run: helper.Run) -> list[tuple[str, str, list[dict]]]:
        return sorted(
            (str(record["command"]), str(record["file"]), list(record["messages"]))
            for record in run.records()
            if record.get("kind") == "diagnostic"
        )

    with helper.start(helper.pyfltr_argv("run"), first) as a, helper.start(helper.pyfltr_argv("run"), second) as b:
        try:
            helper.wait_for(
                lambda: {"first", "second"} <= helper.intervals(log).keys(),
                expected="共有枠を2つとも保持する",
                observed=lambda: helper.describe(log, a, b),
            )
            monkeypatch.setenv("PRE_COMMIT", "1")
            with helper.start(fast_argv, sample) as short_run:
                short_rc = short_run.wait(timeout=30)
                assert short_rc == 1, short_run.stdout + short_run.stderr
                assert any(r.get("command") == "prek" and r.get("status") == "skipped" for r in short_run.records())
                short_diags = _diagnostics(short_run)
                assert [cmd for cmd, _, _ in short_diags] == ["markdownlint", "textlint"]

            monkeypatch.delenv("PRE_COMMIT")
            for label, waiting_argv in (
                ("フック外のprek", fast_argv),
                ("対象9件", nine_files_argv),
                ("ディレクトリ指定", dir_argv),
            ):
                with helper.start(waiting_argv, sample) as waiter:
                    helper.wait_for(
                        lambda: pyfltr.command.execution_slot.waiter_count() == 1,
                        expected=f"{label}が共有枠を待つ",
                        observed=functools.partial(helper.describe, log, waiter),
                    )
                    waiter.process.terminate()
                    waiter.wait(timeout=30)
                helper.wait_for(
                    lambda: pyfltr.command.execution_slot.waiter_count() == 0,
                    expected="待機者が片付く",
                    observed=lambda: f"waiters={pyfltr.command.execution_slot.waiter_count()}",
                )
        finally:
            release.touch()
        assert a.wait(timeout=30) == 0
        assert b.wait(timeout=30) == 0
