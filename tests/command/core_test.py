import pathlib

import pytest

import pyfltr.command.core_
import pyfltr.command.dispatcher
import pyfltr.command.env
import pyfltr.command.glab
import pyfltr.command.mise
import pyfltr.command.only_failed
import pyfltr.command.process
import pyfltr.command.runner
import pyfltr.command.slow_tests
import pyfltr.command.subprojects
import pyfltr.command.targets
import pyfltr.command.tool_resolution
import pyfltr.command.two_step.base
import pyfltr.command.two_step.prettier
import pyfltr.command.two_step.ruff
import pyfltr.config.config
import pyfltr.config.model
import pyfltr.paths
import pyfltr.run_options
import pyfltr.state.cache
import pyfltr.state.only_failed
import pyfltr.tools
import pyfltr.warnings_
from tests import conftest as _testconf


def test_command_result_merge_retry_count() -> None:

    def _make_result(retry_count: int) -> pyfltr.command.core_.CommandResult:
        return pyfltr.command.core_.CommandResult(
            command="mypy",
            command_type="linter",
            commandline=["mypy"],
            returncode=0,
            formatter_failed=False,
            files=1,
            output="",
            elapsed=0.1,
            retry_count=retry_count,
        )

    r1 = _make_result(retry_count=1)
    r2 = _make_result(retry_count=2)
    merged = pyfltr.command.core_.CommandResult.merge([r1, r2])
    assert merged.retry_count == 3


def test_merge_limits_slow_tests_across_subprojects() -> None:

    def _make_result(seconds: list[float]) -> pyfltr.command.core_.CommandResult:
        return pyfltr.command.core_.CommandResult(
            command="pytest",
            command_type="tester",
            commandline=["pytest"],
            returncode=0,
            formatter_failed=False,
            files=1,
            output="",
            elapsed=0.1,
            slow_tests=[pyfltr.command.slow_tests.SlowTest(f"tests/test_{second}.py", "call", second) for second in seconds],
        )

    merged = pyfltr.command.core_.CommandResult.merge([_make_result([1.0, 6.0, 3.0]), _make_result([2.0, 5.0, 4.0])])
    assert [test.seconds for test in merged.slow_tests] == [6.0, 5.0, 4.0, 3.0, 2.0]


def _make_merge_input(returncode: int | None) -> pyfltr.command.core_.CommandResult:
    executed = returncode is not None
    return pyfltr.command.core_.CommandResult(
        command="ruff-check",
        command_type="linter",
        commandline=["uv", "run", "ruff", "check"] if executed else [],
        returncode=returncode,
        formatter_failed=False,
        files=1 if executed else 0,
        output="",
        elapsed=0.1,
        effective_runner="uv" if executed else None,
        runner_source="python-runner" if executed else None,
        runner_fallback="uvx" if executed else None,
    )


@pytest.mark.parametrize(
    ("returncodes", "expected_status", "expected_returncode"),
    [
        ([0, None], "succeeded", 0),
        ([None, 1], "failed", 1),
        ([None, None], "skipped", None),
    ],
)
def test_merge_status_prefers_executed_result(
    returncodes: list[int | None], expected_status: str, expected_returncode: int | None
) -> None:
    merged = pyfltr.command.core_.CommandResult.merge([_make_merge_input(rc) for rc in returncodes])
    assert merged.status == expected_status
    assert merged.returncode == expected_returncode


@pytest.mark.parametrize("executed_returncode", [0, 1])
def test_merge_inherits_commandline_from_executed_result(executed_returncode: int) -> None:
    merged = pyfltr.command.core_.CommandResult.merge([_make_merge_input(None), _make_merge_input(executed_returncode)])
    assert merged.commandline == ["uv", "run", "ruff", "check"]
    assert merged.effective_runner == "uv"
    assert merged.runner_source == "python-runner"
    assert merged.runner_fallback == "uvx"


def test_execution_context_resolves_effective_cwd_and_workspace_root(tmp_path: pathlib.Path) -> None:
    start_cwd = tmp_path / "repo"
    workspace_root = start_cwd
    subproject_cwd = start_cwd / "packages" / "app"
    other_cwd = start_cwd / "packages" / "other"
    subprojects = [
        pyfltr.command.subprojects.Subproject(
            cwd=subproject_cwd,
            relative="packages/app",
            uv_workspace_root=workspace_root,
        ),
        pyfltr.command.subprojects.Subproject(cwd=other_cwd, relative="packages/other"),
    ]
    config = pyfltr.config.config.create_default_config()
    base = pyfltr.command.core_.ExecutionBaseContext(
        config=config,
        all_files=[],
        cache_store=None,
        cache_run_id=None,
        start_cwd=start_cwd,
        subprojects=subprojects,
    )

    root_context = pyfltr.command.core_.ExecutionContext(base=base)
    subproject_context = pyfltr.command.core_.ExecutionContext(base=base, subproject_cwd=subproject_cwd)

    assert root_context.effective_cwd == start_cwd
    assert root_context.uv_workspace_root is None
    assert subproject_context.effective_cwd == subproject_cwd
    assert subproject_context.uv_workspace_root == workspace_root


@pytest.mark.parametrize(
    ("others", "expected"),
    [
        pytest.param([], True, id="only-evaluated"),
        pytest.param(["not_applicable"], True, id="with-no-target-subproject"),
        pytest.param(["skipped"], False, id="with-unfinished-subproject"),
    ],
)
def test_merge_keeps_evaluated_without_launch_only_when_every_subproject_finished(others: list[str], *, expected: bool) -> None:
    evaluated = _testconf.make_command_result("pytest", returncode=0, files=0, command_type="tester")
    evaluated.evaluated_without_launch = True
    results = [evaluated]
    for kind in others:
        other = _testconf.make_command_result("pytest", returncode=None, files=0, command_type="tester")
        other.not_applicable = kind == "not_applicable"
        results.append(other)
    assert pyfltr.command.core_.CommandResult.merge(results).evaluated_without_launch is expected


@pytest.mark.parametrize(("other_only_violations", "expected"), [(True, True), (False, False)])
def test_merge_keeps_processing_failure_among_left_violations(*, other_only_violations: bool, expected: bool) -> None:
    violation = _testconf.make_command_result("ruff-check", returncode=1)
    violation.only_violations_left = True
    other = _testconf.make_command_result("ruff-check", returncode=1)
    other.only_violations_left = other_only_violations
    succeeded = _testconf.make_command_result("ruff-check", returncode=0)

    merged = pyfltr.command.core_.CommandResult.merge([succeeded, violation, other])

    assert merged.only_violations_left is expected
