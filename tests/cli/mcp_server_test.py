import argparse
import contextlib
import dataclasses
import importlib.metadata
import inspect
import json
import pathlib
import shutil
import sys
import typing

import mcp
import mcp.client.stdio
import mcp.server.mcpserver.exceptions
import mcp_types
import pytest

import pyfltr.cli.main
import pyfltr.cli.mcp_grep_tools
import pyfltr.cli.mcp_models
import pyfltr.cli.mcp_run_tools
import pyfltr.cli.mcp_runs_tools
import pyfltr.cli.mcp_server
import pyfltr.cli.pipeline
import pyfltr.command.completion
import pyfltr.command.core_
import pyfltr.command.slow_tests
import pyfltr.command.verification_evidence
import pyfltr.grep_.history
import pyfltr.grep_.preview
import pyfltr.grep_.replacer
import pyfltr.grep_.types
import pyfltr.paths
import pyfltr.state.archive
import pyfltr.state.runs
from tests.conftest import expected_local_time
from tests.conftest import make_command_result as _make_result
from tests.conftest import make_error_location as _make_error
from tests.conftest import seed_archive_run as _seed_run

_COMPLETION_FIELDS: dict[str, typing.Any] = {
    "completion": "not_reached",
    "files_reached": 0,
    "completed_commands": [],
    "incomplete_commands": [],
    "missing_targets": [],
    "fully_excluded_files": [],
}


pytestmark = pytest.mark.usefixtures("mcp_cache")

_ToolError = mcp.server.mcpserver.exceptions.ToolError


def test_diagnostic_model_all_optional() -> None:
    model = pyfltr.cli.mcp_models.DiagnosticModel()
    assert model.command is None
    assert model.file is None
    assert not model.messages


def test_diagnostic_message_model_all_optional() -> None:
    model = pyfltr.cli.mcp_models.DiagnosticMessageModel()
    assert model.line is None
    assert model.severity is None
    assert model.msg is None


def test_collect_tool_summaries_omits_slow_tests_when_absent(tmp_path: pathlib.Path) -> None:
    store = pyfltr.state.archive.ArchiveStore(cache_root=tmp_path)
    run_id = store.start_run(commands=["pytest"])
    store.write_tool_result(run_id, _make_result("pytest", returncode=0, command_type="tester"))
    summaries = pyfltr.state.runs.collect_tool_summaries(store, run_id)
    assert "slow_tests" not in summaries[0]


@pytest.mark.asyncio
async def test_show_run_diagnostics_serializes_optional_meta_conditionally(tmp_path: pathlib.Path) -> None:
    store = pyfltr.state.archive.ArchiveStore(cache_root=tmp_path)
    run_id = store.start_run(commands=["mypy", "pytest"])
    store.write_tool_result(run_id, _make_result("mypy", returncode=0))
    slow_tests = [pyfltr.command.slow_tests.SlowTest("tests/a_test.py::test_x", "call", 1.5)]
    execution = pyfltr.command.verification_evidence.PytestExecution(
        cwd=str(tmp_path),
        files=["tests/a_test.py"],
        file_scope_confirmed=False,
        options=pyfltr.command.verification_evidence.PytestOptions(known=True, workers=2),
        started_at="2026-11-05T00:00:00+00:00",
        finished_at="2026-11-05T00:00:01+00:00",
        returncode=1,
        timed_out=False,
    )
    pytest_result = dataclasses.replace(
        _make_result("pytest", returncode=1, command_type="tester"),
        slow_tests=slow_tests,
        pytest_executions=[execution],
        retry_command="pyfltr run --commands=pytest tests/a_test.py",
        started_at="2026-11-05T00:00:00+00:00",
        finished_at="2026-11-05T00:00:01+00:00",
        launch_boundary_at="2026-11-04T23:59:59.9+00:00",
    )
    store.write_tool_result(run_id, pytest_result)
    store.finalize_run(run_id, exit_code=1)

    result = await pyfltr.cli.mcp_server.build_server().call_tool(
        "show_run_diagnostics",
        {"run_id": run_id, "commands": ["mypy", "pytest"]},
    )
    assert isinstance(result, mcp_types.CallToolResult)
    assert result.structured_content is not None
    serialized_commands = result.structured_content["result"]
    assert isinstance(serialized_commands, list)
    mypy_meta = serialized_commands[0]["command_meta"]
    assert "slow_tests" not in mypy_meta
    assert "pytest_executions" not in mypy_meta
    assert "started_at" not in mypy_meta
    assert "finished_at" not in mypy_meta
    assert "launch_boundary_at" not in mypy_meta
    pytest_meta = serialized_commands[1]["command_meta"]
    assert pytest_meta["launch_boundary_at"] == expected_local_time("2026-11-04T23:59:59.9+00:00")
    assert (pytest_meta["started_at"], pytest_meta["finished_at"]) == (
        expected_local_time(execution.started_at),
        expected_local_time(execution.finished_at),
    )
    assert pytest_meta["slow_tests"] == [test.to_dict() for test in slow_tests]
    assert pytest_meta["pytest_executions"] == [
        {
            **dataclasses.asdict(execution),
            "started_at": expected_local_time(execution.started_at),
            "finished_at": expected_local_time(execution.finished_at),
        }
    ]
    assert {"commandline", "retry_command"}.isdisjoint(pytest_meta)


@pytest.mark.asyncio
async def test_show_run_output_returns_requested_line_range(tmp_path: pathlib.Path) -> None:
    run_id = _seed_run(tmp_path, tool_results=[("pytest", 1, "l1\nl2\nl3\nl4\nl5\n", [])])

    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        first = await client.call_tool("show_run_output", {"run_id": run_id, "commands": ["pytest"], "limit": 2})
        assert first.structured_content is not None
        page = first.structured_content["pytest"]
        assert page == {"text": "l1\nl2\n", "offset": 0, "returned_lines": 2, "total_lines": 5, "next_offset": 2}

        texts = [page["text"]]
        while page["next_offset"] is not None:
            result = await client.call_tool(
                "show_run_output",
                {"run_id": run_id, "commands": ["pytest"], "offset": page["next_offset"], "limit": 2},
            )
            assert result.structured_content is not None
            page = result.structured_content["pytest"]
            texts.append(page["text"])
        assert "".join(texts) == "l1\nl2\nl3\nl4\nl5\n"
        assert page["offset"] == 4

        whole = await client.call_tool("show_run_output", {"run_id": run_id, "commands": ["pytest"]})
        assert whole.structured_content == {"pytest": "l1\nl2\nl3\nl4\nl5\n"}

        from_start = await client.call_tool("show_run_output", {"run_id": run_id, "commands": ["pytest"], "offset": 0})
        assert from_start.structured_content == {
            "pytest": {"text": "l1\nl2\nl3\nl4\nl5\n", "offset": 0, "returned_lines": 5, "total_lines": 5, "next_offset": None}
        }

        rejected = await client.call_tool("show_run_output", {"run_id": run_id, "commands": ["pytest"], "offset": -1})
    assert rejected.is_error
    rejected_texts = [content.text for content in rejected.content if isinstance(content, mcp_types.TextContent)]
    assert any("offset" in text for text in rejected_texts), rejected_texts


@pytest.mark.asyncio
async def test_show_run_diagnostics_returns_requested_message_range(tmp_path: pathlib.Path) -> None:
    errors = [
        _make_error("mypy", "src/a.py", 1, "一件目"),
        _make_error("mypy", "src/a.py", 2, "二件目"),
        _make_error("mypy", "src/b.py", 3, "三件目"),
    ]
    run_id = _seed_run(tmp_path, tool_results=[("mypy", 1, "out", errors)])

    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        ranged = await client.call_tool(
            "show_run_diagnostics", {"run_id": run_id, "commands": ["mypy"], "offset": 1, "limit": 2}
        )
        whole = await client.call_tool("show_run_diagnostics", {"run_id": run_id, "commands": ["mypy"]})
        from_start = await client.call_tool("show_run_diagnostics", {"run_id": run_id, "commands": ["mypy"], "offset": 0})
    assert ranged.structured_content is not None
    (ranged_result,) = ranged.structured_content["result"]
    assert [
        (diagnostic["file"], [message["msg"] for message in diagnostic["messages"]])
        for diagnostic in ranged_result["diagnostics"]
    ] == [("src/a.py", ["二件目"]), ("src/b.py", ["三件目"])]
    assert ranged_result["total_diagnostics"] == 3
    assert ranged_result["next_offset"] is None

    assert whole.structured_content is not None
    (whole_result,) = whole.structured_content["result"]
    assert [len(diagnostic["messages"]) for diagnostic in whole_result["diagnostics"]] == [2, 1]
    assert "total_diagnostics" not in whole_result
    assert "next_offset" not in whole_result

    assert from_start.structured_content is not None
    (from_start_result,) = from_start.structured_content["result"]
    assert from_start_result["diagnostics"] == whole_result["diagnostics"]
    assert from_start_result["total_diagnostics"] == 3
    assert from_start_result["next_offset"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "use_existing_run", "expected_message"),
    [
        ("show_run_diagnostics", False, "run_id が見つかりません"),
        ("show_run_diagnostics", True, "`show_run`"),
        ("show_run_output", False, "run_id が見つかりません"),
        ("show_run_output", True, "`show_run`"),
    ],
    ids=["diagnostics-unknown-run", "diagnostics-unsaved-command", "output-unknown-run", "output-unsaved-command"],
)
async def test_tool_error_message_reaches_client(
    tmp_path: pathlib.Path, tool_name: str, use_existing_run: bool, expected_message: str
) -> None:
    run_id = _seed_run(tmp_path) if use_existing_run else "nonexistent"
    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        result = await client.call_tool(tool_name, {"run_id": run_id, "commands": ["textlint"]})
    assert result.is_error
    texts = [content.text for content in result.content if isinstance(content, mcp_types.TextContent)]
    message = "\n".join(texts)
    assert expected_message in message
    if use_existing_run:
        assert "textlint" in message
        assert message.count(run_id) == 1


def test_execute_mcp_start_failure_guides_troubleshooting(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:

    def _raise() -> typing.NoReturn:
        raise RuntimeError("port busy")

    monkeypatch.setattr(pyfltr.cli.mcp_server, "build_server", _raise)
    with caplog.at_level("ERROR"):
        rc = pyfltr.cli.mcp_server.execute_mcp(argparse.Namespace())
    assert rc == 1
    assert "port busy" in caplog.text
    assert "guide/troubleshooting/" in caplog.text


@pytest.mark.asyncio
async def test_mcp_cli_starts_server_and_lists_tools() -> None:
    params = mcp.client.stdio.StdioServerParameters(
        command=sys.executable,
        args=["-m", "pyfltr", "mcp"],
        cwd=pathlib.Path(__file__).parents[2],
    )
    async with contextlib.AsyncExitStack() as stack:
        read_stream, write_stream = await stack.enter_async_context(mcp.client.stdio.stdio_client(params))
        session = await stack.enter_async_context(mcp.ClientSession(read_stream, write_stream))
        await session.initialize()
        result = await session.list_tools()
    assert "command_info" in {tool.name for tool in result.tools}


@pytest.mark.asyncio
async def test_build_server_registers_eleven_tools() -> None:
    server = pyfltr.cli.mcp_server.build_server()
    tools = await server.list_tools()
    tool_names = {t.name for t in tools}
    expected = {
        "list_runs",
        "show_run",
        "show_run_diagnostics",
        "show_run_output",
        "run",
        "grep",
        "replace",
        "replace_undo",
        "replace_history",
        "command_info",
        "config",
    }
    assert tool_names == expected


@pytest.mark.asyncio
async def test_tools_publish_metadata_for_argument_selection() -> None:
    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        tools = (await client.list_tools()).tools
        instructions = client.instructions
    assert instructions
    assert len(instructions) <= 4096

    annotations = {}
    for tool in tools:
        assert tool.title, tool.name
        assert tool.description is not None and len(tool.description) <= 4096, tool.name
        assert tool.annotations is not None, tool.name
        annotations[tool.name] = (tool.annotations.read_only_hint, tool.annotations.destructive_hint)
        for name, schema in tool.input_schema["properties"].items():
            assert schema.get("description"), f"{tool.name}.{name}"
    read_only = {"list_runs", "show_run", "show_run_diagnostics", "show_run_output", "grep", "replace_history"}
    writes_files = {"run", "replace", "replace_undo", "config"}
    assert {name for name, hints in annotations.items() if hints == (True, None)} == read_only
    assert {name for name, hints in annotations.items() if hints == (None, True)} == writes_files
    assert annotations["command_info"] == (False, False)

    by_name = {tool.name: tool for tool in tools}
    assert by_name["run"].input_schema["properties"]["mode"]["enum"] == ["run", "fast", "ci"]
    assert by_name["replace_history"].input_schema["properties"]["action"]["enum"] == ["list", "show"]
    assert by_name["config"].input_schema["properties"]["action"]["enum"] == ["get", "set", "delete", "list"]


@pytest.mark.asyncio
async def test_tool_grep_publishes_summary_mode_enum() -> None:
    tools = await pyfltr.cli.mcp_server.build_server().list_tools()
    grep_tool = next(tool for tool in tools if tool.name == "grep")
    summary_mode_schema = grep_tool.input_schema["properties"]["summary_mode"]
    assert summary_mode_schema["anyOf"] == [
        {"enum": ["files_with_matches", "count", "files_without_match"], "type": "string"},
        {"type": "null"},
    ]


@pytest.mark.asyncio
async def test_show_run_diagnostics_publishes_projected_contract() -> None:
    tools = await pyfltr.cli.mcp_server.build_server().list_tools()
    tool = next(entry for entry in tools if entry.name == "show_run_diagnostics")
    assert tool.description is not None
    assert "検査対象ファイルの引数列を含まない" in tool.description
    assert tool.output_schema is not None
    command_meta_schema = tool.output_schema["$defs"]["CommandMetaModel"]
    assert set(command_meta_schema["properties"]) == {
        "command",
        "type",
        "status",
        "returncode",
        "files",
        "elapsed",
        "diagnostics",
        "slow_tests",
        "pytest_executions",
        "started_at",
        "finished_at",
        "launch_boundary_at",
    }
    assert "commandline" not in command_meta_schema["properties"]
    assert "hint_urls" not in command_meta_schema["properties"]
    assert "hints" not in command_meta_schema["properties"]
    assert command_meta_schema["properties"]["elapsed"]["anyOf"] == [{"type": "number"}, {"type": "null"}]


def test_build_server_reports_name_and_version() -> None:
    server = pyfltr.cli.mcp_server.build_server()
    assert server.name == "pyfltr"
    assert server.version == importlib.metadata.version("pyfltr2")


def test_execute_mcp_reports_missing_dependency(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setattr(pyfltr.cli.mcp_server, "_mcpserver", None)
    monkeypatch.setattr(pyfltr.cli.mcp_server, "_MCP_IMPORT_ERROR", ImportError("missing API"))
    with caplog.at_level("ERROR", logger="pyfltr.cli.mcp_server"):
        result = pyfltr.cli.mcp_server.execute_mcp(argparse.Namespace())
    assert result == 1
    assert "必要な依存が解決されていません" in caplog.text


@pytest.mark.asyncio
async def test_config_project_warning_uses_mcp_parameter(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    result = await pyfltr.cli.mcp_server.tool_config("set", key="archive-max-age-days", value="7", use_global=False)
    assert result.value == 7
    assert any("use_global=True" in warning for warning in result.warnings)
    assert all("--global" not in warning for warning in result.warnings)


@pytest.mark.asyncio
@pytest.mark.skipif(not shutil.which("yamllint"), reason="yamllint コマンドが環境にない")
async def test_tool_run_yamllint_returns_diagnostics(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_WORKFLOW", "ci")
    work_dir = tmp_path / "workspace"
    work_dir.mkdir()
    (work_dir / "pyproject.toml").write_text("[tool.pyfltr]\nyamllint = true\nrespect-gitignore = false\n", encoding="utf-8")
    (work_dir / ".yamllint.yml").write_text(
        "rules:\n  colons: enable\n  commas: enable\n  truthy:\n    level: warning\n", encoding="utf-8"
    )
    (work_dir / "bad.yaml").write_text("a:  1\nb: [1,2]\nc: yes\n", encoding="utf-8")

    result = await pyfltr.cli.mcp_run_tools.tool_run(paths=["bad.yaml"], commands=["yamllint"], work_dir=str(work_dir))

    assert result.run_id is not None
    assert [(summary.command, summary.status, summary.diagnostics) for summary in result.commands] == [
        ("yamllint", "failed", 3)
    ]
    diagnostics = await pyfltr.cli.mcp_runs_tools.tool_show_run_diagnostics(result.run_id, ["yamllint"])
    messages = sorted(
        (diagnostic.file, message.line, message.col, message.rule, message.severity)
        for diagnostic in diagnostics[0].diagnostics
        for message in diagnostic.messages
    )
    assert messages == [
        ("bad.yaml", 1, 4, "colons", "error"),
        ("bad.yaml", 2, 7, "commas", "error"),
        ("bad.yaml", 3, 4, "truthy", "warning"),
    ]


def test_run_result_new_fields_defaults() -> None:
    result = pyfltr.cli.mcp_models.RunResult(
        run_id="01TESTULID1234567890123456",
        exit_code=0,
        failed=[],
        **_COMPLETION_FIELDS,
    )
    assert result.run_id is not None
    assert result.skipped_reason is None
    assert isinstance(result.retry_commands, dict)
    assert not hasattr(result, "schema_hints")


@pytest.mark.asyncio
async def test_replace_undo_publishes_warnings_schema() -> None:
    tools = await pyfltr.cli.mcp_server.build_server().list_tools()
    tool = next(entry for entry in tools if entry.name == "replace_undo")
    assert tool.output_schema is not None
    assert "warnings" in tool.output_schema["properties"]
    assert tool.output_schema["properties"]["warnings"]["type"] == "array"


@pytest.mark.asyncio
async def test_mcp_show_run_and_replace_final_responses_omit_internal_values(tmp_path: pathlib.Path) -> None:
    run_id = _seed_run(
        tmp_path, commands=["mypy"], tool_results=[("mypy", 1, "error", [_make_error("mypy", "a.py", 1, "boom")])]
    )
    target = tmp_path / "sample.txt"
    target.write_text("foo\n", encoding="utf-8")
    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        overview = await client.call_tool("show_run", {"run_id": run_id})
        assert overview.structured_content is not None
        meta = overview.structured_content["meta"]
        assert set(meta) <= set(pyfltr.cli.mcp_runs_tools.SHOW_RUN_META_KEYS)
        assert {"commands", "files", "started_at"} <= set(meta)
        assert overview.structured_content["run_id"] == run_id
        assert overview.structured_content["timing"]["measured"] is True
        replaced = await client.call_tool("replace", {"pattern": "foo", "replacement": "bar", "paths": [str(target)]})
        assert replaced.structured_content is not None
        assert replaced.structured_content["file_changes"] == [
            {"file": pyfltr.paths.normalize_separators(str(target)), "count": 1}
        ]
        assert replaced.structured_content["total_replacements"] == 1


def test_tool_command_info_check_default_is_false() -> None:
    signature = inspect.signature(pyfltr.cli.mcp_server.tool_command_info)
    assert signature.parameters["check"].default is False


@pytest.mark.asyncio
async def test_tool_command_info_resolves_known_command() -> None:
    result = await pyfltr.cli.mcp_server.tool_command_info("ec")
    assert result.command == "ec"
    assert result.resolved is True
    assert "command" not in result.info
    assert "resolved" not in result.info
    assert "runner" in result.info


@pytest.mark.asyncio
async def test_tool_command_info_rejects_unknown_command() -> None:
    with pytest.raises(_ToolError, match="コマンドが見つかりません"):
        await pyfltr.cli.mcp_server.tool_command_info("unknown-command")


@pytest.mark.asyncio
async def test_tool_config_crud_and_list(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    config_path = tmp_path / "pyproject.toml"
    config_path.write_text("[tool.pyfltr]\njobs = 2\n", encoding="utf-8")

    listed = await pyfltr.cli.mcp_server.tool_config(action="list")
    assert listed.path == str(config_path)
    assert listed.values == {"jobs": 2}

    default_value = await pyfltr.cli.mcp_server.tool_config(action="get", key="archive")
    assert default_value.value is True
    assert default_value.is_default is True

    set_result = await pyfltr.cli.mcp_server.tool_config(action="set", key="jobs", value="4")
    assert set_result.value == 4
    explicit_value = await pyfltr.cli.mcp_server.tool_config(action="get", key="jobs")
    assert explicit_value.value == 4
    assert explicit_value.is_default is False

    deleted = await pyfltr.cli.mcp_server.tool_config(action="delete", key="jobs")
    assert deleted.existed is True
    deleted_again = await pyfltr.cli.mcp_server.tool_config(action="delete", key="jobs")
    assert deleted_again.existed is False


@pytest.mark.asyncio
async def test_tool_config_lists_defaults(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\njobs = 3\n", encoding="utf-8")

    result = await pyfltr.cli.mcp_server.tool_config(action="list", include_defaults=True)

    assert result.values["jobs"] == {"value": 3, "default": False}
    assert result.values["archive"] == {"value": True, "default": True}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"action": "invalid"}, "action"),
        ({"action": "get"}, "key"),
        ({"action": "get", "key": "jobs", "value": "1"}, "value"),
        ({"action": "set", "key": "jobs"}, "key と value"),
        ({"action": "delete"}, "key"),
        ({"action": "delete", "key": "jobs", "value": "1"}, "value"),
        ({"action": "list", "key": "jobs"}, "key と value"),
        ({"action": "get", "key": "jobs", "include_defaults": True}, "include_defaults"),
    ],
)
async def test_tool_config_rejects_invalid_parameter_combinations(
    kwargs: dict[str, typing.Any],
    message: str,
) -> None:
    with pytest.raises(_ToolError, match=message):
        await pyfltr.cli.mcp_server.tool_config(**kwargs)


@pytest.mark.asyncio
async def test_tool_config_rejects_unknown_key(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\n", encoding="utf-8")
    with pytest.raises(_ToolError, match="認識できません") as excinfo:
        await pyfltr.cli.mcp_server.tool_config(action="get", key="unknown-key")
    assert '`config`ツールの`action="list", include_defaults=True`' in str(excinfo.value)


@pytest.mark.asyncio
async def test_tool_config_set_without_pyproject_guides_use_global(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(_ToolError, match="`use_global=True` を指定してください"):
        await pyfltr.cli.mcp_server.tool_config(action="set", key="jobs", value="2")


@pytest.mark.asyncio
async def test_tool_config_returns_current_request_warnings_only(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\n", encoding="utf-8")

    warned = await pyfltr.cli.mcp_server.tool_config(action="set", key="archive", value="false")
    assert len(warned.warnings) == 1
    assert "archive/cache系" in warned.warnings[0]

    clean = await pyfltr.cli.mcp_server.tool_config(action="set", key="jobs", value="2")
    assert not clean.warnings


@pytest.mark.asyncio
async def test_tool_config_global_set_creates_file_and_warns(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    global_path = tmp_path / "config" / "config.toml"
    monkeypatch.setenv("PYFLTR_GLOBAL_CONFIG", str(global_path))

    result = await pyfltr.cli.mcp_server.tool_config(
        action="set",
        key="jobs",
        value="3",
        use_global=True,
    )

    assert result.path == str(global_path)
    assert global_path.is_file()
    assert len(result.warnings) == 1
    assert "通常キー" in result.warnings[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("normal_state", ["executed", "cached", "skipped"])
async def test_show_run_fix_timing_matches_archive_in_cli_and_mcp(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str], normal_state: str
) -> None:
    stored_timing = pyfltr.command.core_.StageTiming(1.125, "2026-12-10T01:00:00Z", "2026-12-10T01:00:01Z", "succeeded")
    store = pyfltr.state.archive.ArchiveStore(cache_root=tmp_path)
    run_id = store.start_run(commands=["ruff-check", "typos"])
    fixed = _make_result("ruff-check", returncode=None if normal_state == "skipped" else 0)
    fixed.cached = normal_state == "cached"
    fixed.elapsed = 2.5
    elapsed = 2.5 if normal_state == "executed" else None
    if normal_state == "executed":
        fixed.started_at = "2026-12-10T01:00:03Z"
        fixed.finished_at = "2026-12-10T01:00:06Z"
    expected_fix = {
        **dataclasses.asdict(stored_timing),
        "started_at": expected_local_time("2026-12-10T01:00:00Z"),
        "finished_at": expected_local_time("2026-12-10T01:00:01Z"),
    }
    fixed.fix_stage_timing = stored_timing
    store.write_tool_result(run_id, fixed)
    store.write_tool_result(run_id, _make_result("typos", returncode=0))
    store.finalize_run(run_id, exit_code=0)

    assert pyfltr.cli.main.run(["show-run", run_id, "--output-format=text"]) == 0
    lines = capsys.readouterr().out.splitlines()
    displayed = "2.500s" if elapsed is not None else "not measured"
    assert any("ruff-check:" in line and f"elapsed={displayed} fix_stage.elapsed=1.125s" in line for line in lines)
    assert all("fix_stage" not in line for line in lines if "typos:" in line)
    assert pyfltr.cli.main.run(["show-run", run_id, "--output-format=json"]) == 0
    cli = {entry["command"]: entry for entry in json.loads(capsys.readouterr().out)["commands"]}
    assert pyfltr.cli.main.run(["show-run", run_id, "--output-format=jsonl"]) == 0
    jsonl = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert {entry["command"]: entry["elapsed"] for entry in jsonl if "fix_stage" in entry} == {"ruff-check": elapsed}
    assert {entry["command"]: entry["fix_stage"] for entry in jsonl if "fix_stage" in entry} == {"ruff-check": expected_fix}
    async with mcp.Client(pyfltr.cli.mcp_server.build_server()) as client:
        overview = await client.call_tool("show_run", {"run_id": run_id})
        assert overview.structured_content is not None
        mcp_entries = {entry["command"]: entry for entry in overview.structured_content["commands"]}
        for page in ({}, {"offset": 0, "limit": 1}):
            diagnostics = await client.call_tool("show_run_diagnostics", {"run_id": run_id, "commands": ["ruff-check"], **page})
            assert not diagnostics.is_error
            assert diagnostics.structured_content is not None
            (diagnostics_entry,) = diagnostics.structured_content["result"]
            assert diagnostics_entry["command_meta"]["elapsed"] == elapsed
            assert ("started_at" in diagnostics_entry["command_meta"]) == (normal_state == "executed")
            assert ("finished_at" in diagnostics_entry["command_meta"]) == (normal_state == "executed")
            assert ("total_diagnostics" in diagnostics_entry) == bool(page)
    for entries in (cli, mcp_entries):
        assert entries["ruff-check"]["elapsed"] == elapsed
        assert entries["ruff-check"]["fix_stage"] == expected_fix
        assert "fix_stage" not in entries["typos"]
    assert store.read_tool_meta(run_id, "ruff-check")["fix_stage"] == expected_fix
