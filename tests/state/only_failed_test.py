import json
import logging
import pathlib
import time
import typing

import pytest

import pyfltr.cli.main
import pyfltr.cli.output_format
import pyfltr.command.only_failed
import pyfltr.output.logging_
import pyfltr.parsing.entry
import pyfltr.run_options
import pyfltr.state.archive
import pyfltr.state.only_failed
import pyfltr.warnings_
from tests import conftest as _testconf
from tests.conftest import make_error_location as _make_error
from tests.conftest import seed_archive_run as _seed_run


def _apply_filter(
    *args: typing.Any, **kwargs: typing.Any
) -> tuple[list[str], dict[str, pyfltr.command.only_failed.ToolTargets] | None, bool]:
    kwargs.setdefault("start_cwd", pathlib.Path.cwd())
    return pyfltr.state.only_failed.apply_filter(*args, **kwargs)


def test_apply_filter_not_only_failed(_only_failed_cache: pathlib.Path) -> None:
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": False})
    commands, targets, exit_early = _apply_filter(args, ["ruff-check"], [])
    assert commands == ["ruff-check"]
    assert targets is None
    assert exit_early is False


def test_apply_filter_builds_per_tool_targets(_only_failed_cache: pathlib.Path) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check", "mypy"],
        exit_code=1,
        tool_results=[
            ("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")]),
            ("mypy", 1, "", [_make_error("mypy", "b.py", 1, "e")]),
        ],
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    all_files = [pathlib.Path("a.py"), pathlib.Path("b.py")]
    commands, targets, exit_early = _apply_filter(args, ["ruff-check", "mypy"], all_files)

    assert exit_early is False
    assert sorted(commands) == ["mypy", "ruff-check"]
    assert targets is not None
    assert targets["ruff-check"].mode == "files"
    assert targets["ruff-check"].files == (pathlib.Path("a.py"),)
    assert targets["mypy"].mode == "files"
    assert targets["mypy"].files == (pathlib.Path("b.py"),)


@pytest.mark.parametrize("files", [[""], ["", "a.py"]])
def test_apply_filter_reruns_whole_tool_for_diagnostic_without_file(_only_failed_cache: pathlib.Path, files: list[str]) -> None:
    errors = [_make_error("mypy", file, 1, "e") for file in files]
    _seed_run(_only_failed_cache, commands=["mypy"], exit_code=1, tool_results=[("mypy", 1, "", errors)])
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    commands, targets, exit_early = _apply_filter(args, ["mypy"], [pathlib.Path("a.py"), pathlib.Path("b.py")])

    assert exit_early is False
    assert commands == ["mypy"]
    assert targets == {"mypy": pyfltr.command.only_failed.ToolTargets.fallback_default()}


@pytest.mark.parametrize("separator", ["\x85", "\u2028", "\u2029"])
def test_apply_filter_reads_diagnostics_with_special_line_separators(_only_failed_cache: pathlib.Path, separator: str) -> None:
    message = f"before{separator}after"
    run_id = _seed_run(
        _only_failed_cache,
        commands=["mypy"],
        exit_code=1,
        tool_results=[("mypy", 1, "", [_make_error("mypy", "a.py", 1, message)])],
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    _, targets, exit_early = _apply_filter(args, ["mypy"], [pathlib.Path("a.py"), pathlib.Path("b.py")])

    assert exit_early is False
    assert targets is not None
    assert targets["mypy"].files == (pathlib.Path("a.py"),)
    diagnostics = pyfltr.state.archive.ArchiveStore().read_tool_diagnostics(run_id, "mypy")
    assert [m["msg"] for d in diagnostics for m in d["messages"]] == [message]


def test_apply_filter_includes_resolution_failed_tools(_only_failed_cache: pathlib.Path) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["shellcheck"],
        exit_code=1,
        tool_results=[("shellcheck", 1, "ツールが見つかりません", [])],
        resolution_failed_tools={"shellcheck"},
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    commands, targets, exit_early = _apply_filter(args, ["shellcheck"], [pathlib.Path("a.sh")])

    assert exit_early is False
    assert commands == ["shellcheck"]
    assert targets is not None
    assert "shellcheck" in targets


def test_apply_filter_fallback_for_missing_diagnostics(_only_failed_cache: pathlib.Path) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["pytest"],
        exit_code=1,
        tool_results=[("pytest", 1, "test failed", [])],
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    commands, targets, exit_early = _apply_filter(args, ["pytest"], [pathlib.Path("tests/t.py")])

    assert exit_early is False
    assert commands == ["pytest"]
    assert targets is not None
    assert targets["pytest"].mode == "fallback"


@pytest.mark.parametrize("name", ["tool.json", "diagnostics.jsonl"])
@pytest.mark.parametrize("content", ['{"file": "a', "[]"])
def test_apply_filter_reruns_whole_tool_for_broken_record(_only_failed_cache: pathlib.Path, name: str, content: str) -> None:
    run_id = _seed_run(
        _only_failed_cache,
        commands=["mypy", "ruff-check"],
        exit_code=1,
        tool_results=[("mypy", 1, "", []), ("ruff-check", 0, "", [])],
    )
    tool_dir = pyfltr.state.archive.ArchiveStore().runs_dir / run_id / "tools" / "mypy"
    (tool_dir / name).write_text(content, encoding="utf-8")
    if name == "tool.json":
        (tool_dir / "diagnostics.jsonl").unlink()
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    commands, targets, exit_early = _apply_filter(args, ["mypy", "ruff-check"], [pathlib.Path("a.py")])

    assert exit_early is False
    assert commands == ["mypy"]
    assert targets is not None and targets["mypy"].mode == "fallback"
    warnings = [w["message"] for w in pyfltr.warnings_.collected_warnings() if w["source"] == "only-failed"]
    assert len(warnings) == (1 if name == "tool.json" else 0)


def test_apply_filter_skip_for_empty_targets_intersection(_only_failed_cache: pathlib.Path) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[
            ("ruff-check", 1, "", [_make_error("ruff-check", "b.py", 1, "e")]),
        ],
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    _, _, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")])
    assert exit_early is True


def test_apply_filter_per_tool_exclusion_logs_reason(
    _only_failed_cache: pathlib.Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check", "mypy"],
        exit_code=1,
        tool_results=[
            ("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")]),
            ("mypy", 1, "", [_make_error("mypy", "b.py", 1, "e")]),
        ],
    )
    monkeypatch.setattr(pyfltr.output.logging_.text_logger, "propagate", True)
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    all_files = [pathlib.Path("a.py")]
    with caplog.at_level(logging.INFO, logger="pyfltr.textout"):
        commands, targets, exit_early = _apply_filter(args, ["ruff-check", "mypy"], all_files)
    assert exit_early is False
    assert commands == ["ruff-check"]
    assert targets is not None and "mypy" not in targets
    assert "mypy:" in caplog.text
    assert "交差しません" in caplog.text


def test_apply_filter_early_exit_no_runs(_only_failed_cache: pathlib.Path) -> None:
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    commands, targets, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")])
    assert exit_early is True
    assert commands == ["ruff-check"]
    assert targets is None


def test_apply_filter_early_exit_no_failures(_only_failed_cache: pathlib.Path) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=0,
        tool_results=[("ruff-check", 0, "", [])],
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    _, _, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")])
    assert exit_early is True


def test_apply_filter_does_not_reuse_interrupted_run(
    _only_failed_cache: pathlib.Path, caplog: pytest.LogCaptureFixture
) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")])],
    )
    store = pyfltr.state.archive.ArchiveStore(_only_failed_cache)
    interrupted_id = store.start_run(commands=["ruff-check"])
    try:
        store.record_interruption(interrupted_id, "keyboard_interrupt", finished_at="2026-11-26T00:00:00+00:00")
    finally:
        store.release_run(interrupted_id)

    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    files = [pathlib.Path("a.py")]
    _, targets, exit_early = _apply_filter(args, ["ruff-check"], files)
    assert targets is not None and targets["ruff-check"].files == tuple(files)
    assert exit_early is False

    _, targets, exit_early = _apply_filter(args, ["ruff-check"], files, from_run=interrupted_id)
    assert targets is None and exit_early is True
    assert "結果が確定していない" in caplog.text


def test_apply_filter_intersects_with_targets(_only_failed_cache: pathlib.Path) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[
            (
                "ruff-check",
                1,
                "",
                [
                    _make_error("ruff-check", "a.py", 1, "e"),
                    _make_error("ruff-check", "b.py", 2, "e"),
                ],
            ),
        ],
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    all_files = [pathlib.Path("a.py")]
    _, targets, exit_early = _apply_filter(args, ["ruff-check"], all_files)

    assert exit_early is False
    assert targets is not None
    assert targets["ruff-check"].mode == "files"
    assert targets["ruff-check"].files == (pathlib.Path("a.py"),)


def test_apply_filter_matches_targets_with_dot_dot_and_outside_relative(_only_failed_cache: pathlib.Path) -> None:
    start = _only_failed_cache / "proj"
    outside = (_only_failed_cache / "outside" / "out.md").as_posix()
    _seed_run(
        _only_failed_cache,
        commands=["markdownlint"],
        exit_code=1,
        tool_results=[
            (
                "markdownlint",
                1,
                "",
                [_make_error("markdownlint", "a.md", 1, "e"), _make_error("markdownlint", outside, 1, "e")],
            ),
        ],
        cwd=start,
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    all_files = [pathlib.Path("sub/../a.md"), pathlib.Path("../outside/out.md")]
    commands, targets, exit_early = _apply_filter(args, ["markdownlint"], all_files, start_cwd=start)

    assert exit_early is False
    assert commands == ["markdownlint"]
    assert targets is not None
    assert targets["markdownlint"].files == tuple(all_files)


def test_apply_filter_from_run_full_id(_only_failed_cache: pathlib.Path) -> None:
    run_id = _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")])],
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    _, targets, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")], from_run=run_id)
    assert exit_early is False
    assert targets is not None
    assert "ruff-check" in targets


def test_apply_filter_from_run_prefix(_only_failed_cache: pathlib.Path) -> None:
    run_id = _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")])],
    )
    prefix = run_id[:8]
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    _, targets, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")], from_run=prefix)
    assert exit_early is False
    assert targets is not None
    assert "ruff-check" in targets


def test_apply_filter_from_run_latest(_only_failed_cache: pathlib.Path) -> None:
    _seed_run(_only_failed_cache, commands=["ruff-check"], exit_code=0)
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")])],
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    _, targets, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")], from_run="latest")
    assert exit_early is False
    assert targets is not None


@pytest.mark.parametrize("from_run", [None, "latest"])
def test_apply_filter_ignores_newer_run_in_other_cwd(
    _only_failed_cache: pathlib.Path, tmp_path: pathlib.Path, from_run: str | None
) -> None:
    start_cwd = tmp_path / "proj"
    start_cwd.mkdir()
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")])],
        cwd=start_cwd,
    )
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=0,
        tool_results=[("ruff-check", 0, "", [])],
        cwd=tmp_path / "other",
    )
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    commands, targets, exit_early = _apply_filter(
        args, ["ruff-check"], [pathlib.Path("a.py")], start_cwd=start_cwd, from_run=from_run
    )
    assert exit_early is False
    assert commands == ["ruff-check"]
    assert targets is not None
    assert targets["ruff-check"].files == (pathlib.Path("a.py"),)


def test_apply_filter_early_exit_without_run_in_same_cwd(_only_failed_cache: pathlib.Path, tmp_path: pathlib.Path) -> None:
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")])],
        cwd=tmp_path / "other",
    )
    start_cwd = tmp_path / "proj"
    start_cwd.mkdir()
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    commands, targets, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")], start_cwd=start_cwd)
    assert exit_early is True
    assert commands == ["ruff-check"]
    assert targets is None
    warnings = [w for w in pyfltr.warnings_.collected_warnings() if w["source"] == "only-failed"]
    assert len(warnings) == 1
    assert "--from-run" in warnings[0]["hint"]


def test_apply_filter_skips_runs_without_cwd_or_unfinished(_only_failed_cache: pathlib.Path, tmp_path: pathlib.Path) -> None:
    start_cwd = tmp_path / "proj"
    start_cwd.mkdir()
    _seed_run(
        _only_failed_cache,
        commands=["ruff-check"],
        exit_code=1,
        tool_results=[("ruff-check", 1, "", [_make_error("ruff-check", "a.py", 1, "e")])],
        cwd=start_cwd,
    )
    legacy_run_id = _seed_run(
        _only_failed_cache, commands=["ruff-check"], exit_code=0, tool_results=[("ruff-check", 0, "", [])]
    )
    store = pyfltr.state.archive.ArchiveStore(cache_root=_only_failed_cache)
    legacy_meta_path = store.runs_dir / legacy_run_id / "meta.json"
    legacy_meta = json.loads(legacy_meta_path.read_text(encoding="utf-8"))
    del legacy_meta["cwd"]
    legacy_meta_path.write_text(json.dumps(legacy_meta), encoding="utf-8")
    time.sleep(0.002)
    running_run_id = store.start_run(commands=["ruff-check"], files=1, cwd=str(start_cwd))
    try:
        args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
        commands, targets, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")], start_cwd=start_cwd)
    finally:
        store.release_run(running_run_id)
    assert exit_early is False
    assert commands == ["ruff-check"]
    assert targets is not None


def test_apply_filter_from_run_not_found(_only_failed_cache: pathlib.Path, caplog: pytest.LogCaptureFixture) -> None:
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    with caplog.at_level(logging.WARNING, logger="pyfltr.state.only_failed"):
        commands, targets, exit_early = _apply_filter(
            args, ["ruff-check"], [pathlib.Path("a.py")], from_run="nonexistent-run-id"
        )
    assert exit_early is True
    assert targets is None
    assert commands == ["ruff-check"]
    assert "--from-run" in caplog.text


def test_apply_filter_from_run_ambiguous_prefix(_only_failed_cache: pathlib.Path, caplog: pytest.LogCaptureFixture) -> None:
    run_ids = [_seed_run(_only_failed_cache) for _ in range(3)]
    shared = _testconf.shared_prefix_length(run_ids[0], run_ids[1])
    if shared < 1:
        pytest.skip("共通プレフィックスが無いケースは曖昧判定にならない")
    prefix = run_ids[0][:shared]

    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    with caplog.at_level(logging.WARNING, logger="pyfltr.state.only_failed"):
        _, targets, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")], from_run=prefix)
    assert exit_early is True
    assert targets is None
    assert "--from-run" in caplog.text


def test_apply_filter_archive_unreadable_guides_permission_and_full_run(
    _only_failed_cache: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:

    def _raise(*_args: object, **_kwargs: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(pyfltr.state.archive.ArchiveStore, "__init__", _raise)
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    _, _, exit_early = _apply_filter(args, ["ruff-check"], [pathlib.Path("a.py")])
    assert exit_early is True
    warnings = [w for w in pyfltr.warnings_.collected_warnings() if w["source"] == "only-failed"]
    assert len(warnings) == 1
    assert "スキップしました" in warnings[0]["message"]
    assert "読み取り権限を確認してください" in warnings[0]["hint"]
    assert "--only-failed を外して全体を実行" in warnings[0]["hint"]


def test_apply_filter_selects_legacy_subproject_pytest_failure(_only_failed_cache: pathlib.Path) -> None:
    body = (
        "================================= FAILURES =================================\n"
        "_______________________________ test_a ________________________________\n"
        "tests/x_test.py:3: in test_a\n"
        "    assert value\n"
        "E   AssertionError: assert 0\n"
        "========================= short test summary info ==========================\n"
        "FAILED tests/x_test.py::test_a - AssertionError: assert 0\n"
    )
    errors = pyfltr.parsing.entry.parse_errors("pytest", body)
    assert [error.file for error in errors] == ["tests/x_test.py"]
    run_id = _seed_run(
        _only_failed_cache,
        commands=["pytest"],
        exit_code=1,
        tool_results=[("pytest", 1, f"# subproject: pkg_a\n{body}\n# subproject: pkg_b\n", errors)],
    )
    meta_path = _only_failed_cache / "runs" / run_id / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    del meta[pyfltr.state.archive.DIAGNOSTIC_PATHS_META_KEY]
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    all_files = [pathlib.Path("pkg_a/tests/x_test.py"), pathlib.Path("pkg_b/tests/x_test.py")]

    commands, targets, exit_early = _apply_filter(args, ["pytest"], all_files, from_run=run_id)

    assert exit_early is False
    assert commands == ["pytest"]
    assert targets is not None
    assert targets["pytest"].files == (pathlib.Path("pkg_a/tests/x_test.py"),)


def test_apply_filter_selects_legacy_subproject_mypy_failure(_only_failed_cache: pathlib.Path) -> None:
    body = "src/sample.py:3: error: Incompatible types in assignment  [assignment]\n"
    errors = pyfltr.parsing.entry.parse_errors("mypy", body)
    assert [error.file for error in errors] == ["src/sample.py"]
    run_id = _seed_run(
        _only_failed_cache,
        commands=["mypy"],
        exit_code=1,
        tool_results=[("mypy", 1, f"# subproject: app\n{body}\n# subproject: lib\n", errors)],
    )
    meta_path = _only_failed_cache / "runs" / run_id / "meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    del meta[pyfltr.state.archive.DIAGNOSTIC_PATHS_META_KEY]
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    args = pyfltr.run_options.RunOptions.from_values({"only_failed": True})
    all_files = [pathlib.Path("app/src/sample.py"), pathlib.Path("lib/src/sample.py")]

    commands, targets, exit_early = _apply_filter(args, ["mypy"], all_files, from_run=run_id)

    assert exit_early is False
    assert commands == ["mypy"]
    assert targets is not None
    assert targets["mypy"].files == (pathlib.Path("app/src/sample.py"),)
