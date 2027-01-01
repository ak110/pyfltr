import concurrent.futures
import dataclasses
import json
import os
import pathlib
import shutil
import subprocess
import sys
import threading
import typing

import pytest

import pyfltr.command.core_
import pyfltr.command.dispatcher
import pyfltr.command.mypy_cache
import pyfltr.command.only_failed
import pyfltr.command.process
import pyfltr.command.runner
import pyfltr.command.tool_version
import pyfltr.config.config
import pyfltr.paths
import pyfltr.run_options
import pyfltr.state.cache
import pyfltr.warnings_
from tests import conftest as _testconf


def test_execute_command_direct_missing_returns_failed_result(tmp_path: pathlib.Path) -> None:
    target = tmp_path / "sample.md"
    target.write_text("# title\n")

    config = pyfltr.config.config.create_default_config()
    config.values["js-runner"] = "direct"
    config.values["textlint"] = True

    original_cwd = pathlib.Path.cwd()
    try:
        os.chdir(tmp_path)
        result = pyfltr.command.dispatcher.execute_command(
            "textlint", _testconf.make_args(), _testconf.make_execution_context(config, [target])
        )
        assert result.status == "resolution_failed"
        assert result.failed is True
        assert "node_modules" in result.output
        assert "pnpm install" in result.output
        assert "pnpx" in result.output
    finally:
        os.chdir(original_cwd)


def test_execute_command_python_tool_missing_emits_runner_guidance(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "a.py"
    target.write_text("x = 1\n")

    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True
    config.values["mypy-runner"] = "direct"

    monkeypatch.setattr("shutil.which", lambda *_a, **_k: None)
    monkeypatch.setattr("pyfltr.command.runner.ensure_uv_available", lambda: False)
    monkeypatch.setattr("pyfltr.command.runner.ensure_uvx_available", lambda: False)
    monkeypatch.setattr("pyfltr.command.runner.cwd_has_uv_lock", lambda *_args: False)

    original_cwd = pathlib.Path.cwd()
    try:
        os.chdir(tmp_path)
        result = pyfltr.command.dispatcher.execute_command(
            "mypy", _testconf.make_args(), _testconf.make_execution_context(config, [target])
        )
        assert result.status == "resolution_failed"
        assert "PATH 上にありません" in result.output
        assert "mypy-runner" in result.output
        assert "mypy-path" in result.output
    finally:
        os.chdir(original_cwd)


@pytest.mark.parametrize("command", ["semgrep", "sqlfluff"])
def test_uvx_default_tool_missing_returns_resolution_failed_with_individual_package_guidance(
    command: str,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    suffix = ".sql" if command == "sqlfluff" else ".py"
    target = tmp_path / f"sample{suffix}"
    target.write_text("SELECT 1;\n" if command == "sqlfluff" else "x = 1\n")
    config = pyfltr.config.config.create_default_config()
    config.values[command] = True
    monkeypatch.setattr(pyfltr.command.runner, "ensure_uvx_available", lambda: False)
    monkeypatch.setattr("shutil.which", lambda _name: None)

    result = pyfltr.command.dispatcher.execute_command(
        command,
        _testconf.make_args(allow_external_paths=True),
        _testconf.make_execution_context(config, [target]),
    )

    assert result.status == "resolution_failed"
    assert f"uv add --dev {command}" in result.output
    assert f'{command}-runner = "direct"' in result.output
    assert "pyfltr2[python]" not in result.output
    assert f'{command}-runner = "uvx"' not in result.output


def test_execute_command_mise_not_registered_emits_switch_guidance(
    tmp_path: pathlib.Path,
) -> None:
    target = tmp_path / "a.py"
    target.write_text("x = 1\n")

    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True
    config.values["mypy-runner"] = "mise"

    original_cwd = pathlib.Path.cwd()
    try:
        os.chdir(tmp_path)
        result = pyfltr.command.dispatcher.execute_command(
            "mypy", _testconf.make_args(), _testconf.make_execution_context(config, [target])
        )
        assert result.status == "resolution_failed"
        assert "miseバックエンド" in result.output
        assert "mypy-runner" in result.output
    finally:
        os.chdir(original_cwd)


def test_uv_audit_below_minimum_version_is_not_downgraded_by_severity(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    pyfltr.command.tool_version._get_tool_version.cache_clear()  # pylint: disable=protected-access  # テスト間の隔離
    target = tmp_path / "pyproject.toml"
    target.write_text("[project]\nname = 'example'\n")

    def _fake_which(name: str, **kwargs: typing.Any) -> str:
        del kwargs
        return f"/usr/bin/{name}"

    def _fake_run(
        commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any
    ) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=list(commandline), returncode=0, stdout="uv 0.10.9", timeout_exceeded=False
        )

    monkeypatch.setattr("shutil.which", _fake_which)
    monkeypatch.setattr(pyfltr.command.process, "run_process_loop", _fake_run)
    config = pyfltr.config.config.create_default_config()
    config.values["uv-audit"] = True
    config.values["uv-audit-severity"] = "warning"
    result = pyfltr.command.dispatcher.execute_command(
        "uv-audit", _testconf.make_args(allow_external_paths=True), _testconf.make_execution_context(config, [target])
    )
    assert result.status == "resolution_failed"


def test_auto_args_included_in_commandline(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "sample.py"
    target.write_text("x = 1\n")

    proc = subprocess.CompletedProcess(["pylint"], returncode=0, stdout="")
    mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    config = pyfltr.config.config.create_default_config()
    config.values["pylint"] = True
    result = pyfltr.command.dispatcher.execute_command(
        "pylint", _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )
    assert "--load-plugins=pylint_pydantic" in result.commandline


def test_execute_command_propagates_severity_to_result(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "sample.py"
    target.write_text("x = 1\n")

    proc = subprocess.CompletedProcess(["pylint"], returncode=1, stdout="some lint failure")
    mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    config = pyfltr.config.config.create_default_config()
    config.values["pylint"] = True
    config.values["pylint-severity"] = "warning"
    result = pyfltr.command.dispatcher.execute_command(
        "pylint", _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )
    assert result.severity == "warning"
    assert result.status == "warning"


def test_execute_command_resolves_arid_paths_from_subproject_cwd(
    mocker, monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    monkeypatch.chdir(tmp_path)
    subproject_cwd = tmp_path / "packages" / "app"
    target = subproject_cwd / "src" / "sample.py"
    target.parent.mkdir(parents=True)
    target.write_text("x = 1\n")
    output = json.dumps(
        {
            "findings": [
                {
                    "code": "DUP001",
                    "lines": 12,
                    "context": "function",
                    "scope": "module",
                    "occurrences": 1,
                    "distribution": "same-file",
                    "locations": [{"path": "src/sample.py", "start_line": 1, "end_line": 12}],
                }
            ]
        }
    )
    proc = pyfltr.command.process.CompletedProcessWithTimeoutInfo(args=["arid"], returncode=1, stdout=output)
    mocker.patch("pyfltr.command.process.run_process", return_value=proc)
    config = pyfltr.config.config.create_default_config()
    config.values["arid"] = True
    relative_target = target.relative_to(tmp_path)
    base = pyfltr.command.core_.ExecutionBaseContext(
        config=config,
        all_files=[relative_target],
        cache_store=None,
        cache_run_id=None,
        start_cwd=tmp_path,
        subproject_files={subproject_cwd: [relative_target]},
    )
    ctx = pyfltr.command.core_.ExecutionContext(base=base, subproject_cwd=subproject_cwd)

    result = pyfltr.command.dispatcher.execute_command("arid", _testconf.make_args(), ctx)

    assert [error.file for error in result.errors] == ["packages/app/src/sample.py"]


def test_execute_command_pytest_config_conflict_emits_warning(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "sample_test.py"
    target.write_text("def test_sample():\n    assert True\n")
    proc = pyfltr.command.process.CompletedProcessWithTimeoutInfo(
        args=["pytest"],
        returncode=0,
        stdout="""============================= test session starts ==============================
rootdir: /tmp/project
configfile: pytest.ini (WARNING: ignoring pytest config in pyproject.toml!)
""",
    )
    mocker.patch("pyfltr.command.process.run_process", return_value=proc)
    config = pyfltr.config.config.create_default_config()
    config.values["pytest"] = True
    pyfltr.warnings_.clear()
    try:
        result = pyfltr.command.dispatcher.execute_command(
            "pytest",
            _testconf.make_args(),
            _testconf.make_execution_context(config, [target], start_cwd=tmp_path),
        )
        warnings = [warning for warning in pyfltr.warnings_.collected_warnings() if warning["source"] == "config-conflict"]
        assert result.status == "succeeded"
        assert len(warnings) == 1
        assert "pytest.ini" in warnings[0]["message"]
        assert "pyproject.toml" in warnings[0]["message"]
        assert "設定を集約" in warnings[0]["hint"]
    finally:
        pyfltr.warnings_.clear()


def test_pass_filenames_false_omits_targets(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "sample.ts"
    target.write_text("const x = 1;\n")

    proc = subprocess.CompletedProcess(["tsc"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    config = pyfltr.config.config.create_default_config()
    config.values["tsc"] = True
    assert config["tsc-pass-filenames"] is False

    result = pyfltr.command.dispatcher.execute_command(
        "tsc", _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )

    assert mock_run.call_count == 1
    cmdline = mock_run.call_args_list[0][0][0]
    assert str(target) not in cmdline
    assert result.status == "succeeded"


def test_pass_filenames_true_includes_targets(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "sample.py"
    target.write_text("x = 1\n")

    proc = subprocess.CompletedProcess(["ruff"], returncode=0, stdout="")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    config = pyfltr.config.config.create_default_config()
    config.values["ruff-check"] = True
    result = pyfltr.command.dispatcher.execute_command(
        "ruff-check", _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )

    assert mock_run.call_count == 1
    cmdline = mock_run.call_args_list[0][0][0]
    assert str(target) in cmdline
    assert result.status == "succeeded"


def test_textlint_file_arguments_for_execution_and_cache(tmp_path: pathlib.Path, mocker) -> None:
    cwd = tmp_path / "sub"
    cwd.mkdir()
    targets = [pathlib.Path("sub", name) for name in ("a{b,c}.md", "-draft.md")]
    for target in targets:
        (tmp_path / target).write_text("## A", encoding="utf-8")
    config = pyfltr.config.config.create_default_config()
    config.values["textlint-path"] = sys.executable
    base = pyfltr.command.core_.ExecutionBaseContext(
        config=config,
        cache_store=None,
        cache_run_id=None,
        start_cwd=tmp_path,
        all_files=targets,
        subproject_files={cwd: targets},
    )
    ctx = pyfltr.command.core_.ExecutionContext(base=base, subproject_cwd=cwd)
    convert = mocker.spy(pyfltr.paths, "file_argument")
    run = mocker.patch(
        "pyfltr.command.process.run_process",
        return_value=pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=[],
            returncode=0,
            stdout="[]",
        ),
    )
    commands = []
    for headings in ([], ["## A"], ["## A"]):
        config.values["exclude-fence-under"] = headings
        convert.reset_mock()
        result = pyfltr.command.dispatcher.execute_command("textlint", _testconf.make_args(), ctx)
        assert result.status == "succeeded"
        assert [call.args[0] for call in convert.call_args_list] == sorted(targets)
        params = run.call_args.args[0].params
        assert params.cache_commandline[-2:] == ["./-draft.md", "a[z-${]b,c}.md"]
        if headings:
            assert params.commandline[-2].endswith("/sub/-draft.md")
            assert params.commandline[-1].endswith("/sub/a[z-${]b,c}.md")
        else:
            assert params.commandline == params.cache_commandline
        commands.append(params)
    assert commands[0].cache_commandline == commands[1].cache_commandline == commands[2].cache_commandline
    assert commands[1].commandline != commands[2].commandline


def test_parallel_linters_read_independent_masked_files(tmp_path: pathlib.Path, mocker) -> None:
    doc = tmp_path / "sample.md"
    doc.write_text("bad\n## A\n~~~\nhidden\n~~~\n", encoding="utf-8")
    config = pyfltr.config.config.create_default_config()
    config.values.update(
        {"exclude-fence-under": ["## A"], "textlint-path": sys.executable, "markdownlint-path": sys.executable}
    )
    ctx = _testconf.make_execution_context(
        config, [doc], start_cwd=tmp_path, cache_store=pyfltr.state.cache.CacheStore(tmp_path / "cache")
    )
    mocker.patch("pyfltr.command.cache_policy.textlint_rule_versions", return_value=())
    ready = threading.Barrier(2, timeout=10)

    def lint(commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any) -> subprocess.CompletedProcess[str]:
        path = next(pathlib.Path(arg) for arg in commandline if arg.endswith(".md"))
        ready.wait()
        assert path.read_text(encoding="utf-8") == "bad\n## A\n~~~\n\n~~~\n"
        return subprocess.CompletedProcess(commandline, 1, stdout="bad")

    mocker.patch("pyfltr.command.process.run_subprocess", side_effect=lint)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(pyfltr.command.dispatcher.execute_command, name, _testconf.make_args(), ctx)
            for name in ("markdownlint", "textlint")
        ]
        results = [future.result() for future in futures]
    assert all(result.failed and result.output == "bad" for result in results)
    paths = {pathlib.Path(arg) for result in results for arg in result.commandline if arg.endswith(".md")}
    assert len(paths) == 2
    assert not any(path.exists() for path in paths)


@pytest.mark.parametrize("layout", ["named", "explicit", "yaml", "conditional"])
def test_textlint_cache_uses_installed_rule_version(mocker, tmp_path: pathlib.Path, *, layout: str) -> None:
    if shutil.which("node") is None:
        pytest.skip("Node.js is not installed")
    target = tmp_path / "foo.md"
    target.write_text("# title\n", encoding="utf-8")
    explicit_base = layout == "explicit"
    config_name = ".textlintrc.yaml" if layout == "yaml" else ".textlintrc.json"
    config_content = "rules:\n  example: off\n" if layout == "yaml" else '{"rules":{"example":true}}'
    (tmp_path / config_name).write_text(config_content, encoding="utf-8", newline="\r\n" if layout == "yaml" else None)
    modules = tmp_path / "node_modules"
    executable = modules / ".bin" / ("textlint.cmd" if os.name == "nt" else "textlint")
    executable.parent.mkdir(parents=True)
    executable.touch()

    def install(name: str, version: str, **fields: object) -> pathlib.Path:
        metadata = modules / name / "package.json"
        metadata.parent.mkdir(parents=True, exist_ok=True)
        (metadata.parent / "index.js").touch()
        package = name.rsplit("/node_modules/", 1)[-1]
        metadata.write_text(json.dumps({"name": package, "version": version, **fields}), encoding="utf-8")
        return metadata

    install("textlint", "15.0.0")
    loader = install("@textlint/config-loader", "1.0.0").parent
    (loader / "config-util.js").write_text("exports.isPresetRuleKey = () => false;", encoding="utf-8")
    (loader / "textlint-module-resolver.js").write_text(
        """
const path = require("node:path");
exports.TextLintModuleResolver = class {
    constructor({rulesBaseDirectory}) { this.base = rulesBaseDirectory; }
    resolveRulePackageName(name) {
        const moduleName = "textlint-rule-" + name;
        return {moduleName, filePath: require.resolve(this.base ? path.join(this.base, moduleName) : moduleName)};
    }
};
""",
        encoding="utf-8",
    )
    rc = install("rc-config-loader", "1.0.0").parent
    (rc / "index.js").write_text(
        r"""
const fs = require("node:fs");
exports.rcFile = (_name, {configFileName}) => {
    const content = fs.readFileSync(configFileName, "utf8").replaceAll("\r\n", "\n");
    const config = content === "rules:\n  example: off\n" ? {rules: {example: "off"}} : JSON.parse(content);
    return {filePath: configFileName, config};
};
""",
        encoding="utf-8",
    )
    rule_fields: dict[str, object] = {"dependencies": {"rule-provider": "*"}}
    if explicit_base:
        rule_fields.update({"main": "lib/index.js", "exports": "./index.js"})
    rule = install("textlint-rule-example", "1.0.0", **rule_fields)
    install("rule-provider", "1.0.0", dependencies={"textlint-rule-child": "*"})
    dependency = install("textlint-rule-child", "1.0.0")
    child = "textlint-rule-child"
    if layout == "conditional":
        provider = install(
            "rule-provider",
            "1.0.0",
            exports={"require": "./index.js", "import": "./esm/index.js"},
            dependencies={child: "*"},
        ).parent
        (provider / "esm").mkdir()
        (provider / "esm" / "index.js").touch()
        child = "rule-provider/esm/node_modules/textlint-rule-child"
        dependency = install(child, "1.0.0")
    if explicit_base:
        main = rule.parent / "lib" / "index.js"
        main.parent.mkdir()
        main.touch()
        install("textlint-rule-example/node_modules/rule-provider", "0.5.0")
        install("textlint-rule-example/lib/node_modules/rule-provider", "1.0.0", dependencies={"textlint-rule-child": "*"})
    shadow = modules / "rule-provider" / "node_modules" / "textlint-rule-child"
    shadow.mkdir(parents=True)
    (shadow / "package.json").write_text('{"name":"textlint-rule-child","version":"0.0.1"}', encoding="utf-8")
    store = pyfltr.state.cache.CacheStore(cache_root=tmp_path / ".cache")
    mock_run = mocker.patch(
        "pyfltr.command.process.run_subprocess",
        return_value=subprocess.CompletedProcess(["textlint"], returncode=0, stdout="ok"),
    )
    config = pyfltr.config.config.create_default_config()
    config.values["textlint"] = True
    config.values["textlint-runner"] = "direct"
    config.values["textlint-path"] = str(executable)
    base_args = ["--rules-base-directory", str(modules)] if explicit_base else []
    config.values["textlint-extend-args"] = base_args

    def execute(run_id: str) -> pyfltr.command.core_.CommandResult:
        return pyfltr.command.dispatcher.execute_command(
            "textlint",
            _testconf.make_args(),
            _testconf.make_execution_context(config, [target], cache_store=store, cache_run_id=run_id, start_cwd=tmp_path),
        )

    assert not execute("first").cached
    assert execute("same").cached_from == "first"
    assert mock_run.call_count == 1
    install("textlint-rule-example", "2.0.0", **rule_fields)
    assert not execute("changed").cached
    assert execute("same-new").cached_from == "changed"
    assert mock_run.call_count == 2
    install(child, "2.0.0")
    assert not execute("changed-child").cached
    assert execute("same-child").cached_from == "changed-child"
    assert mock_run.call_count == 3
    config.values["textlint-extend-args"] = ["--rules-base-directory", str(tmp_path / "external")]
    assert not execute("unverified-base").cached
    assert not execute("unverified-base-again").cached
    assert mock_run.call_count == 5
    config.values["textlint-extend-args"] = base_args
    dependency.unlink()
    assert not execute("unknown").cached
    assert not execute("still-unknown").cached
    assert mock_run.call_count == 7


def test_execute_command_non_cacheable_skips_cache(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "foo.py"
    target.write_text("x = 1\n")
    cache_root = tmp_path / ".cache"
    store = pyfltr.state.cache.CacheStore(cache_root=cache_root)

    mocker.patch(
        "pyfltr.command.process.run_subprocess",
        return_value=subprocess.CompletedProcess(["mypy"], returncode=0, stdout=""),
    )

    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True

    pyfltr.command.dispatcher.execute_command(
        "mypy",
        _testconf.make_args(),
        _testconf.make_execution_context(config, [target], cache_store=store, cache_run_id="01ABCDEFGH"),
    )
    assert not list(cache_root.rglob("*.json"))


def test_execute_command_only_failed_targets_files_override(mocker, tmp_path: pathlib.Path) -> None:
    file_a = tmp_path / "a.py"
    file_b = tmp_path / "b.py"
    file_a.write_text("x = 1\n")
    file_b.write_text("y = 2\n")

    mock_run = mocker.patch(
        "pyfltr.command.process.run_subprocess",
        return_value=subprocess.CompletedProcess(["ruff"], returncode=0, stdout=""),
    )

    config = pyfltr.config.config.create_default_config()
    config.values["ruff-check"] = True

    result = pyfltr.command.dispatcher.execute_command(
        "ruff-check",
        _testconf.make_args(),
        _testconf.make_execution_context(
            config, [file_a, file_b], only_failed_targets=pyfltr.command.only_failed.ToolTargets.with_files([file_b])
        ),
    )

    assert mock_run.call_count == 1
    cmdline = mock_run.call_args_list[0][0][0]
    assert str(file_b) in cmdline
    assert str(file_a) not in cmdline
    assert result.target_files == [file_b]


def test_execute_command_only_failed_targets_fallback_uses_all_files(mocker, tmp_path: pathlib.Path) -> None:
    file_a = tmp_path / "a.py"
    file_a.write_text("x = 1\n")

    mock_run = mocker.patch(
        "pyfltr.command.process.run_subprocess",
        return_value=subprocess.CompletedProcess(["ruff"], returncode=0, stdout=""),
    )

    config = pyfltr.config.config.create_default_config()
    config.values["ruff-check"] = True

    pyfltr.command.dispatcher.execute_command(
        "ruff-check",
        _testconf.make_args(),
        _testconf.make_execution_context(
            config, [file_a], only_failed_targets=pyfltr.command.only_failed.ToolTargets.fallback_default()
        ),
    )

    assert mock_run.call_count == 1
    cmdline = mock_run.call_args_list[0][0][0]
    assert str(file_a) in cmdline


def test_execute_command_only_failed_targets_none_uses_default(mocker, tmp_path: pathlib.Path) -> None:
    file_a = tmp_path / "a.py"
    file_a.write_text("x = 1\n")

    mock_run = mocker.patch(
        "pyfltr.command.process.run_subprocess",
        return_value=subprocess.CompletedProcess(["ruff"], returncode=0, stdout=""),
    )

    config = pyfltr.config.config.create_default_config()
    config.values["ruff-check"] = True

    pyfltr.command.dispatcher.execute_command(
        "ruff-check",
        _testconf.make_args(),
        _testconf.make_execution_context(config, [file_a], only_failed_targets=None),
    )

    assert mock_run.call_count == 1
    cmdline = mock_run.call_args_list[0][0][0]
    assert str(file_a) in cmdline


def test_execute_command_uv_runner_on_non_python_tool_emits_runner_change_hint(
    tmp_path: pathlib.Path,
) -> None:
    target = tmp_path / "sample.txt"
    target.write_text("hello\n")

    config = pyfltr.config.config.create_default_config()
    config.values["typos"] = True
    config.values["typos-runner"] = "uv"

    result = pyfltr.command.dispatcher.execute_command(
        "typos", _testconf.make_args(), _testconf.make_execution_context(config, [target])
    )
    assert result.status == "resolution_failed"
    warnings = pyfltr.warnings_.collected_warnings()
    runner_warnings = [w for w in warnings if w["source"] == "tool-resolve" and "Python系" in w["message"]]
    assert len(runner_warnings) == 1
    assert "PYTHON_TOOL_BIN" not in runner_warnings[0]["message"]
    assert "typos-runner" in runner_warnings[0].get("hint", "")
    assert "direct" in runner_warnings[0]["hint"]


def test_execute_command_uv_path_does_not_have_emits_uv_add_hint(
    mocker, tmp_path: pathlib.Path, setup_uv_runner: typing.Callable[..., None]
) -> None:
    target = tmp_path / "sample.py"
    target.write_text("x = 1\n")

    setup_uv_runner(uv_lock=True, uv_available=True)

    proc = subprocess.CompletedProcess(
        ["uv", "run", "--frozen", "mypy"],
        returncode=2,
        stdout="error: project 'sample' does not have 'mypy' as a dependency\n",
    )
    mocker.patch("pyfltr.command.process.run_subprocess", return_value=proc)

    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True

    pyfltr.command.dispatcher.execute_command("mypy", _testconf.make_args(), _testconf.make_execution_context(config, [target]))

    warnings = pyfltr.warnings_.collected_warnings()
    uv_warnings = [w for w in warnings if w["source"] == "tool-resolve" and "uv経路でのツール起動に失敗" in w["message"]]
    assert len(uv_warnings) == 1
    hint = uv_warnings[0].get("hint", "")
    assert "uv add --dev" in hint
    assert "pyfltr2[python]" in hint


@dataclasses.dataclass(frozen=True)
class _CapturedCall:
    cwd: pathlib.Path | None
    env: dict[str, str]


@pytest.fixture(name="captured_calls")
def _captured_calls(monkeypatch: pytest.MonkeyPatch) -> list[_CapturedCall]:
    captured: list[_CapturedCall] = []

    def _fake_run(
        commandline: list[str],
        env: dict[str, str],
        on_output: typing.Callable[[str], None] | None = None,
        *,
        cwd: pathlib.Path | None = None,
        **kwargs: object,
    ) -> pyfltr.command.process.CompletedProcessWithTimeoutInfo:
        del on_output, kwargs
        captured.append(_CapturedCall(cwd=cwd, env=dict(env)))
        return pyfltr.command.process.CompletedProcessWithTimeoutInfo(
            args=commandline,
            returncode=0,
            stdout="",
            timeout_exceeded=False,
        )

    monkeypatch.setattr(pyfltr.command.process, "run_process_loop", _fake_run)
    return captured


def _captured_cwds(calls: list[_CapturedCall]) -> list[pathlib.Path | None]:
    return [call.cwd for call in calls]


@pytest.mark.parametrize(
    ("command", "suffix"),
    [
        pytest.param("typos", ".txt", id="plain"),
        pytest.param("prettier", ".js", id="prettier"),
    ],
)
def test_single_project_uses_start_cwd(
    command: str,
    suffix: str,
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    captured_calls: list[_CapturedCall],
) -> None:
    work_dir = tmp_path / "project"
    work_dir.mkdir()
    target = pathlib.Path(f"sample{suffix}")
    (work_dir / target).write_text("const value = 1;\n" if suffix == ".js" else "value\n", encoding="utf-8")
    server_cwd = tmp_path / "server"
    server_cwd.mkdir()
    monkeypatch.chdir(server_cwd)

    config = pyfltr.config.config.create_default_config()
    config.values[command] = True
    config.values[f"{command}-path"] = command
    ctx = _testconf.make_execution_context(config, [target], start_cwd=work_dir)

    result = pyfltr.command.dispatcher.execute_command(command, _testconf.make_args(), ctx)

    assert result.status == "succeeded"
    assert captured_calls
    assert set(_captured_cwds(captured_calls)) == {work_dir}
    assert pathlib.Path.cwd() == server_cwd


def test_subproject_overrides_start_cwd(
    tmp_path: pathlib.Path,
    captured_calls: list[_CapturedCall],
) -> None:
    start_cwd = tmp_path / "repo"
    subproject_cwd = start_cwd / "package"
    subproject_cwd.mkdir(parents=True)
    target = pathlib.Path("package/sample.txt")
    (start_cwd / target).write_text("value\n", encoding="utf-8")
    config = pyfltr.config.config.create_default_config()
    config.values["typos"] = True
    config.values["typos-path"] = "typos"
    base = pyfltr.command.core_.ExecutionBaseContext(
        config=config,
        all_files=[target],
        cache_store=None,
        cache_run_id=None,
        start_cwd=start_cwd,
        subproject_files={subproject_cwd: [target]},
    )
    ctx = pyfltr.command.core_.ExecutionContext(base=base, subproject_cwd=subproject_cwd)

    result = pyfltr.command.dispatcher.execute_command("typos", _testconf.make_args(), ctx)

    assert result.status == "succeeded"
    assert _captured_cwds(captured_calls) == [subproject_cwd]


def _setup_python_tool_runner(monkeypatch: pytest.MonkeyPatch, *, uv_available: bool) -> None:
    monkeypatch.setattr(pyfltr.command.runner, "cwd_has_uv_lock", lambda *_args: True)
    monkeypatch.setattr(pyfltr.command.runner, "ensure_uv_available", lambda: uv_available)
    if not uv_available:
        monkeypatch.setattr(
            "shutil.which",
            lambda name, **_kwargs: f"/fake/bin/{name}" if name in pyfltr.command.runner.PYTHON_TOOL_BIN.values() else None,
        )


def _make_python_target(work_dir: pathlib.Path) -> pathlib.Path:
    work_dir.mkdir(parents=True, exist_ok=True)
    target = pathlib.Path("sample.py")
    (work_dir / target).write_text("value = 1\n", encoding="utf-8")
    return target


def test_uv_runner_drops_virtual_env(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    captured_calls: list[_CapturedCall],
) -> None:
    monkeypatch.setenv("VIRTUAL_ENV", str(tmp_path / "other" / ".venv"))
    _setup_python_tool_runner(monkeypatch, uv_available=True)
    work_dir = tmp_path / "project"
    target = _make_python_target(work_dir)

    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True
    ctx = _testconf.make_execution_context(config, [target], start_cwd=work_dir)

    result = pyfltr.command.dispatcher.execute_command("mypy", _testconf.make_args(), ctx)

    assert result.status == "succeeded"
    assert result.effective_runner == "uv"
    assert captured_calls
    assert all("VIRTUAL_ENV" not in call.env for call in captured_calls)


def test_direct_runner_keeps_virtual_env(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    captured_calls: list[_CapturedCall],
) -> None:
    virtual_env = str(tmp_path / "other" / ".venv")
    monkeypatch.setenv("VIRTUAL_ENV", virtual_env)
    _setup_python_tool_runner(monkeypatch, uv_available=False)
    work_dir = tmp_path / "project"
    target = _make_python_target(work_dir)

    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True
    ctx = _testconf.make_execution_context(config, [target], start_cwd=work_dir)

    result = pyfltr.command.dispatcher.execute_command("mypy", _testconf.make_args(), ctx)

    assert result.status == "succeeded"
    assert result.effective_runner == "direct"
    assert captured_calls
    assert all(call.env["VIRTUAL_ENV"] == virtual_env for call in captured_calls)


def test_subproject_uv_run_uses_subproject_cwd_without_virtual_env(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    captured_calls: list[_CapturedCall],
) -> None:
    start_cwd = tmp_path / "repo"
    subproject_cwd = start_cwd / "package"
    monkeypatch.setenv("VIRTUAL_ENV", str(start_cwd / ".venv"))
    _setup_python_tool_runner(monkeypatch, uv_available=True)
    subproject_cwd.mkdir(parents=True)
    target = pathlib.Path("package/sample.py")
    (start_cwd / target).write_text("value = 1\n", encoding="utf-8")

    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True
    base = pyfltr.command.core_.ExecutionBaseContext(
        config=config,
        all_files=[target],
        cache_store=None,
        cache_run_id=None,
        start_cwd=start_cwd,
        subproject_files={subproject_cwd: [target]},
    )
    ctx = pyfltr.command.core_.ExecutionContext(base=base, subproject_cwd=subproject_cwd)

    result = pyfltr.command.dispatcher.execute_command("mypy", _testconf.make_args(), ctx)

    assert result.status == "succeeded"
    assert _captured_cwds(captured_calls) == [subproject_cwd]
    assert all("VIRTUAL_ENV" not in call.env for call in captured_calls)


@pytest.mark.real_mise_subprocess
@pytest.mark.parametrize("stop", ["timeout", "interrupt"])
def test_mise_stops_before_version_probe(tmp_path: pathlib.Path, mocker, stop: str) -> None:
    config = pyfltr.config.config.create_default_config()
    ctx = _testconf.make_execution_context(config, [pathlib.Path("sample.sh")], start_cwd=tmp_path)
    mocker.patch("pyfltr.command.mise.get_mise_active_tools", _testconf.real_get_mise_active_tools)
    mocker.patch("pyfltr.executable.find_executable", return_value=sys.executable)
    launch = mocker.patch("pyfltr.executable.launch_arguments", side_effect=AssertionError("unexpected launch"))

    real_run = pyfltr.command.process.run_subprocess

    def run(commandline: list[str], **kwargs: typing.Any) -> subprocess.CompletedProcess[str]:
        if commandline[1] != "ls":
            return real_run(commandline, **kwargs)
        if stop == "timeout":
            raise pyfltr.command.process.TimeoutExceededExecution(output="not trusted", elapsed=1, timeout=1)
        pyfltr.command.process.terminate_active_processes()
        return subprocess.CompletedProcess(commandline, 0, stdout="{}", stderr="")

    mocker.patch("pyfltr.command.process.run_subprocess", side_effect=run)
    result = pyfltr.command.dispatcher.execute_command("shellcheck", _testconf.make_args(), ctx)
    if stop == "timeout":
        assert result.resolution_failed
        assert "command-timeout" in result.output
    else:
        assert result.execution_interrupted
    launch.assert_not_called()


def test_interrupted_linter_returns_interrupted_result(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupt(request: pyfltr.command.core_.ExecutionRequest) -> typing.NoReturn:
        del request
        raise pyfltr.command.process.InterruptedExecution

    config = pyfltr.config.config.create_default_config()
    config.values["ruff-check-path"] = "stub"
    ctx = _testconf.make_execution_context(config, [pathlib.Path("target.py")], start_cwd=tmp_path)
    monkeypatch.setattr(pyfltr.command.process, "run_process", interrupt)

    result = pyfltr.command.dispatcher.execute_command("ruff-check", _testconf.make_args(), ctx)

    assert result.execution_interrupted


def test_mypy_receives_default_cache_dir_and_internal_error_is_not_retried(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "foo.py"
    target.write_text("x = 1\n")
    mock_run = mocker.patch(
        "pyfltr.command.process.run_subprocess",
        return_value=subprocess.CompletedProcess(["mypy"], returncode=2, stdout="foo.py: error: INTERNAL ERROR -- x\n"),
    )
    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True

    result = pyfltr.command.dispatcher.execute_command(
        "mypy", _testconf.make_args(), _testconf.make_execution_context(config, [target], start_cwd=tmp_path)
    )

    assert mock_run.call_count == 1
    expected = f"--cache-dir={pyfltr.command.mypy_cache.default_cache_dir(tmp_path)}"
    assert expected in mock_run.call_args.args[0]
    assert expected in result.commandline
    assert result.status == "failed"
    assert result.retry_count == 0


def test_mypy_unwritable_lock_reports_a_failed_command(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "foo.py"
    target.write_text("x = 1\n", encoding="utf-8")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess")
    mocker.patch("pyfltr.file_lock.FileLock.try_acquire", side_effect=PermissionError("test"))
    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True
    ctx = _testconf.make_execution_context(config, [target], start_cwd=tmp_path)

    result = pyfltr.command.dispatcher.execute_command("mypy", _testconf.make_args(), ctx)

    mock_run.assert_not_called()
    assert result.status == "failed"
    assert "ロックを取得できません" in result.output


def test_mypy_interrupted_while_waiting_for_cache_lock_does_not_start(mocker, tmp_path: pathlib.Path) -> None:
    target = tmp_path / "foo.py"
    target.write_text("x = 1\n")
    mock_run = mocker.patch("pyfltr.command.process.run_subprocess")
    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True
    ctx = dataclasses.replace(
        _testconf.make_execution_context(config, [target], start_cwd=tmp_path), is_interrupted=lambda: True
    )
    held = threading.Event()
    release = threading.Event()

    def hold_cache() -> None:
        with pyfltr.command.mypy_cache.hold(pyfltr.command.mypy_cache.default_cache_dir(tmp_path).resolve()):
            held.set()
            release.wait(timeout=30)

    holder = threading.Thread(target=hold_cache)
    holder.start()
    try:
        assert held.wait(timeout=10)
        result = pyfltr.command.dispatcher.execute_command("mypy", _testconf.make_args(), ctx)
    finally:
        release.set()
        holder.join()

    mock_run.assert_not_called()
    assert result.execution_interrupted


def test_execute_command_npx_env(npm_project: pathlib.Path, captured_calls: list[_CapturedCall]) -> None:
    target = _make_python_target(npm_project)
    config = pyfltr.config.config.create_default_config()
    config.values["mypy"] = True
    config.values["mypy-path"] = "npx"
    ctx = _testconf.make_execution_context(config, [target], start_cwd=npm_project)
    result = pyfltr.command.dispatcher.execute_command("mypy", _testconf.make_args(), ctx)
    assert result.status == "succeeded"
    assert captured_calls
    assert all("NPM_CONFIG_MINIMUM_RELEASE_AGE" not in call.env for call in captured_calls)


@pytest.mark.parametrize("command", ["ty", "arid"])
@pytest.mark.parametrize("scope", ["full", "explicit", "changed", "retry", "short"])
def test_windows_large_project_arguments(command: str, scope: str, mocker, tmp_path: pathlib.Path) -> None:
    mocker.patch.object(pyfltr.command.dispatcher, "os").name = "nt"
    config = pyfltr.config.config.create_default_config()
    config.values[f"{command}-path"] = command
    files = [pathlib.Path(f"source dir/module{i}.py") for i in range(1 if scope == "short" else 3000)]
    args = pyfltr.run_options.RunOptions(
        ci=True,
        targets=files if scope == "explicit" else [],
        changed_since="HEAD" if scope == "changed" else None,
        only_failed=scope == "retry",
    )
    ctx = _testconf.make_execution_context(config, files, start_cwd=tmp_path)
    proc = pyfltr.command.process.CompletedProcessWithTimeoutInfo(args=[command], returncode=0, stdout="")
    run = mocker.patch("pyfltr.command.process.run_process", return_value=proc)
    result = pyfltr.command.dispatcher.execute_command(command, args, ctx)
    run.assert_called_once()
    params = run.call_args.args[0].params
    assert result.target_files == files
    if scope == "full":
        assert len(subprocess.list2cmdline(params.commandline).encode("utf-16-le")) < 32767 * 2
        assert params.commandline[-1] == "."
        assert not any(arg.endswith(".py") for arg in params.commandline)
    else:
        assert params.commandline[-len(files) :] == [str(path) for path in files]


def test_execute_command_does_not_start_tool_after_interruption(tmp_path: pathlib.Path) -> None:
    config = pyfltr.config.config.create_default_config()
    config.values["ruff-check-path"] = sys.executable
    config.values["ruff-check-args"] = ["-c", "open('started', 'w').close()"]
    ctx = _testconf.make_execution_context(config, [pathlib.Path("target.py")], start_cwd=tmp_path)
    ctx = dataclasses.replace(ctx, is_interrupted=lambda: True)

    result = pyfltr.command.dispatcher.execute_command("ruff-check", _testconf.make_args(), ctx)

    assert result.execution_interrupted
    assert not (tmp_path / "started").exists()


@pytest.mark.parametrize("command", ["uv-sort", "cargo-fmt", "dotnet-format", "custom-format"])
@pytest.mark.parametrize(
    ("returncode", "changed", "expected"),
    [(0, False, "succeeded"), (0, True, "formatted"), (2, False, "failed")],
)
def test_plain_formatter_reports_rewrites_and_failures(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path, command: str, returncode: int, changed: bool, expected: str
) -> None:
    names = {"uv-sort": "pyproject.toml", "cargo-fmt": "a.rs", "dotnet-format": "a.cs", "custom-format": "a.txt"}
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pyfltr.custom-commands.custom-format]\ntype = "formatter"\ntargets = "*.txt"\n', encoding="utf-8"
    )
    target = pathlib.Path(names[command])
    (tmp_path / target).touch()

    def run(commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any) -> subprocess.CompletedProcess[str]:
        if changed:
            with (tmp_path / target).open("a", encoding="utf-8") as file:
                file.write("\n")
        return subprocess.CompletedProcess(commandline, returncode, stdout="")

    monkeypatch.setattr(pyfltr.command.process, "run_subprocess", run)
    config = pyfltr.config.config.load_config(config_dir=tmp_path)
    result = pyfltr.command.dispatcher.execute_command(
        command, _testconf.make_args(), _testconf.make_execution_context(config, [target], start_cwd=tmp_path)
    )
    if command == "custom-format" and returncode != 0:
        expected = "formatted"
    assert result.status == expected
    assert result.fixed_files == ([target.as_posix()] if changed else [])


def test_project_wide_formatter_reports_rewrite_outside_targets(
    monkeypatch: pytest.MonkeyPatch, tmp_path: pathlib.Path
) -> None:
    for name in ("a.rs", "b.rs"):
        (tmp_path / name).touch()

    def run(commandline: list[str], *_args: typing.Any, **_kwargs: typing.Any) -> subprocess.CompletedProcess[str]:
        (tmp_path / "b.rs").write_text("changed\n", encoding="utf-8")
        return subprocess.CompletedProcess(commandline, 0, stdout="")

    monkeypatch.setattr(pyfltr.command.process, "run_subprocess", run)
    config = pyfltr.config.config.create_default_config()
    context = _testconf.make_execution_context(config, [pathlib.Path("a.rs")], start_cwd=tmp_path)
    result = pyfltr.command.dispatcher.execute_command("cargo-fmt", _testconf.make_args(), context)
    assert result.status == "formatted"
    assert result.fixed_files == ["b.rs"]
