from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import shutil
import subprocess
import sys

import pytest

import pyfltr.state.archive


@dataclasses.dataclass(frozen=True)
class _Case:
    tool: str
    """pyfltrコマンド名。"""

    workspace: str
    """`tests/smoke_data/`配下のサブディレクトリ名。pyfltrのcwdに採用する。"""

    targets: tuple[str, ...]
    """workspaceからの相対パスでpyfltrへ渡すターゲット。"""

    required_bins: tuple[str, ...] = ()
    """ローカル実行時に存在を要求するバイナリ名。
    すべてが見つかった場合のみ実行する。CI実行時は要求の有無に関わらず実行する。
    """

    git_required: bool = False
    """テスト実行前に対象のworkspaceで`git init`が必要か否か。
    pre-commitやgitleaksのようにgit管理を前提とするツール向け。
    """


_CASES: tuple[_Case, ...] = (
    _Case("ruff-format", "basic", ("sample.py",)),
    _Case("ruff-check", "basic", ("sample.py",)),
    _Case("pylint", "basic", ("sample.py",)),
    _Case("mypy", "basic", ("sample.py",)),
    _Case("pyright", "basic", ("sample.py",)),
    _Case("ty", "basic", ("sample.py",)),
    _Case("arid", "basic", ("sample.py",)),
    _Case("pytest", "basic", ("sample_test.py",)),
    _Case("uv-sort", "uv_sort_workspace", ("pyproject.toml",)),
    _Case("prettier", "ts_workspace", ("sample.ts",), required_bins=("pnpm",)),
    _Case("tsc", "ts_workspace", ("sample.ts",), required_bins=("pnpm",)),
    _Case("eslint", "ts_workspace", ("sample.ts",), required_bins=("pnpm",)),
    _Case("biome", "ts_workspace", ("sample.ts",), required_bins=("pnpm",)),
    _Case("oxlint", "ts_workspace", ("sample.ts",), required_bins=("pnpm",)),
    _Case("vitest", "ts_workspace", ("sample.test.ts",), required_bins=("pnpm",)),
    _Case("markdown-structure", "basic", ("sample.md",)),
    _Case("comment-check", "comment_check_workspace", ("sample.py",)),
    _Case("test-copies", "basic", ("sample_test.py",)),
    _Case("shfmt", "basic", ("sample.sh",), required_bins=("mise",)),
    _Case("taplo", "basic", ("sample.toml",), required_bins=("mise",)),
    _Case("actionlint", "basic", (".github/workflows/ci.yaml",), required_bins=("mise",)),
    _Case("pinact", "pinact_workspace", (".github/workflows/pinned.yaml",), required_bins=("mise",)),
    _Case("ec", "basic", ("sample.txt",), required_bins=("mise",)),
    _Case("hadolint", "basic", ("Dockerfile",), required_bins=("mise",)),
    _Case("gitleaks", "basic", ("sample.txt",), required_bins=("mise",), git_required=True),
    _Case("shellcheck", "basic", ("sample.sh",), required_bins=("shellcheck",)),
    _Case("yamllint", "basic", ("sample.yaml",), required_bins=("yamllint",)),
    _Case("typos", "basic", ("sample.txt",), required_bins=("typos",)),
    _Case("pre-commit", "pre_commit_workspace", ("sample.py",), required_bins=("pre-commit",), git_required=True),
    _Case("prek", "prek_workspace", ("sample.py",), required_bins=("prek",), git_required=True),
)


_PYTHON_INDEPENDENT_BINS: frozenset[str] = frozenset({"mise", "pnpm", "prek", "shellcheck", "typos"})


_REPO_ROOT: pathlib.Path = pathlib.Path(__file__).resolve().parents[2]


_SMOKE_DATA_ROOT: pathlib.Path = _REPO_ROOT / "tests" / "smoke_data"


_RUN_WITH_MAX_VERSION = """
import sys
import pyfltr.cli.main
import pyfltr.command.runner
command, max_version = sys.argv.pop(1), sys.argv.pop(1)
pyfltr.command.runner._JS_TOOL_PNPX_PACKAGE_SPEC[command] += f" <={max_version}"
pyfltr.cli.main.main()
"""


_OK_STATUSES: frozenset[str] = frozenset({"succeeded", "formatted"})


def _is_ci() -> bool:
    return bool(os.environ.get("CI"))


def _ensure_required_bins(case: _Case) -> None:
    missing = [name for name in case.required_bins if shutil.which(name) is None]
    if not missing:
        return
    message = f"{case.tool}: required binaries missing: {', '.join(missing)}"
    if _is_ci():
        pytest.fail(message)
    pytest.skip(message)


def _prepare_workspace(case: _Case, tmp_path: pathlib.Path) -> pathlib.Path:
    src = _SMOKE_DATA_ROOT / case.workspace
    dst = tmp_path / case.workspace
    shutil.copytree(src, dst)
    if case.git_required:
        subprocess.run(["git", "init", "--quiet"], cwd=dst, check=True)
        subprocess.run(["git", "add", "--all"], cwd=dst, check=True)
        subprocess.run(
            ["git", "-c", "user.email=smoke@example.com", "-c", "user.name=smoke", "commit", "--quiet", "-m", "smoke"],
            cwd=dst,
            check=True,
        )
    return dst


def _run_pyfltr(
    workspace: pathlib.Path,
    command: str,
    targets: tuple[str, ...],
    env: dict[str, str] | None = None,
    *,
    no_fix: bool = False,
    archive: bool = False,
    max_version: str | None = None,
) -> list[dict]:
    cmd = [
        sys.executable,
        *(["-c", _RUN_WITH_MAX_VERSION, command, max_version] if max_version else ["-m", "pyfltr"]),
        "run",
        f"--commands={command}",
        *([] if archive else ["--no-archive"]),
        "--no-cache",
        *(["--no-fix"] if no_fix else []),
        "--no-clear",
        "--output-format=jsonl",
        *targets,
    ]
    proc = subprocess.run(
        cmd,
        cwd=workspace,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        env=env,
    )
    records: list[dict] = []
    for line in proc.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError as exc:
            pytest.fail(f"JSONLへ非JSON行が混入しました: {line!r}: {exc}. stderr=\n{proc.stderr}")
    if not records:
        pytest.fail(f"pyfltr produced no JSONL output. stderr=\n{proc.stderr}\nstdout=\n{proc.stdout}")
    assert records[-1].get("kind") == "summary", f"終端summaryがありません: {records} stderr={proc.stderr}"
    assert records[-1]["exit"] == proc.returncode, f"終了コードとsummaryが一致しません: {proc.stderr}"
    return records


def _extract_command_record(records: list[dict], command: str) -> dict | None:
    for record in reversed(records):
        if record.get("kind") == "command" and record.get("command") == command:
            return record
    return None


def test_extract_command_record_returns_last_matching_record() -> None:
    records = [
        {"kind": "command", "command": "other", "status": "succeeded"},
        {"kind": "command", "command": "target", "status": "running"},
        {"kind": "command", "command": "target", "status": "succeeded"},
    ]

    assert _extract_command_record(records, "target") == records[-1]


def test_extract_command_record_returns_none_without_matching_record() -> None:
    records = [{"kind": "command", "command": "other", "status": "succeeded"}]

    assert _extract_command_record(records, "target") is None


@pytest.mark.smoke
@pytest.mark.timeout(300)
@pytest.mark.usefixtures("_disable_faulthandler_timeout")
@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            case,
            id=case.tool,
            marks=[pytest.mark.python_independent] if _PYTHON_INDEPENDENT_BINS.intersection(case.required_bins) else [],
        )
        for case in _CASES
    ],
)
def test_tool_smoke(case: _Case, tmp_path: pathlib.Path) -> None:
    _assert_tool_runs(case, tmp_path)


@pytest.mark.smoke
@pytest.mark.python_independent
@pytest.mark.timeout(300)
@pytest.mark.usefixtures("_disable_faulthandler_timeout")
@pytest.mark.parametrize("target", ["markdownlint", "textlint", "markdownlint-names"])
def test_pnpx_tools_smoke(target: str, tmp_path: pathlib.Path) -> None:
    if target == "markdownlint":
        _assert_tool_runs(_Case("markdownlint", "basic", ("sample.md",), required_bins=("pnpm",)), tmp_path)
    elif target == "textlint":
        _assert_tool_runs(
            _Case("textlint", "textlint_workspace", ("sample.md",), required_bins=("pnpm",)),
            tmp_path,
            max_version=os.environ.get("SMOKE_TEXTLINT_MAX_VERSION"),
        )
    else:
        _ensure_required_bins(_Case("markdownlint", "names", (), required_bins=("pnpm",)))
        _assert_markdownlint_checks_names(tmp_path / "names")


def _assert_markdownlint_checks_names(workspace: pathlib.Path) -> None:
    names = ["!x.md", "#x.md", "(app)/page.md", "[id]/page.md", "a[b].md", "a{b,c}.md", "e(f).md", "plain.md", "日本 語.md"]
    outside = workspace.parent / "out"
    names.append((outside / "g(h){i,j}.md").as_posix())
    ignored = ["ignored(1).md", "skip(2).md", (outside / "skip" / "other(1).md").as_posix()]
    similar = ["azb,c}.md", (outside / "g(h)zi,j}.md").as_posix()]
    for name in [*names, *ignored, *similar]:
        (workspace / name).parent.mkdir(parents=True, exist_ok=True)
        (workspace / name).write_text("# T\n\n\ntext\n", encoding="utf-8")
    options = workspace / ".markdownlint-cli2.jsonc"
    options.write_text(
        json.dumps({"ignores": ["ignored*.md"], "globs": ["!skip*", f"!{outside.as_posix()}/skip/**"]}), encoding="utf-8"
    )
    (workspace / "pyproject.toml").write_text("[tool.pyfltr]\nmarkdownlint = true\n", encoding="utf-8")
    targets = ("--allow-external-paths", *names, *ignored)

    records = _run_pyfltr(workspace, "markdownlint", targets, no_fix=True)
    assert sorted(record["file"] for record in records if record.get("kind") == "diagnostic") == sorted(names)

    records = _run_pyfltr(workspace, "markdownlint", targets)
    assert records[-1]["exit"] == 0, records
    for name in names:
        assert (workspace / name).read_text(encoding="utf-8") == "# T\n\ntext\n"
    for name in [*ignored, *similar]:
        assert (workspace / name).read_text(encoding="utf-8") == "# T\n\n\ntext\n"

    options.write_text(json.dumps({"globs": ["**/plain.md"]}), encoding="utf-8")
    records = _run_pyfltr(workspace, "markdownlint", ("--allow-external-paths", ignored[-1]), no_fix=True)
    assert [record["file"] for record in records if record.get("kind") == "diagnostic"] == [ignored[-1]]

    (workspace / "plain.md").write_text("# T\n\n\ntext\n", encoding="utf-8")
    records = _run_pyfltr(workspace, "markdownlint", ("--allow-external-paths", "plain.md", ignored[-1]), no_fix=True)
    assert records[-1]["diagnostics"] == 2
    assert {record["file"] for record in records if record.get("kind") == "diagnostic"} == {"plain.md", ignored[-1]}
    records = _run_pyfltr(workspace, "markdownlint", ("--allow-external-paths", "plain.md", ignored[-1]))
    assert set(records[-1]["applied_fixes"]) == {"plain.md", ignored[-1]}
    assert records[-1]["commands_summary"]["no_issues"]["formatted"] == 1


def _assert_tool_runs(case: _Case, tmp_path: pathlib.Path, *, max_version: str | None = None) -> None:
    _ensure_required_bins(case)
    workspace = _prepare_workspace(case, tmp_path)
    records = _run_pyfltr(workspace, case.tool, case.targets, max_version=max_version)
    record = _extract_command_record(records, case.tool)
    assert record is not None, f"{case.tool}: command record not found in JSONL output: {records}"
    status = record.get("status")
    assert status in _OK_STATUSES, f"{case.tool}: unexpected status={status!r} record={record}"


@pytest.mark.smoke
@pytest.mark.timeout(300)
@pytest.mark.usefixtures("_disable_faulthandler_timeout")
@pytest.mark.parametrize(
    ("tool", "source", "rule", "column", "severity"),
    [
        ("ruff-check", "print(missing_name)\n", "F821", 7, "error"),
        ("mypy", 'value: int = "wrong"\n', "assignment", None, None),
    ],
)
def test_python_tools_report_real_failure_diagnostics(
    tmp_path: pathlib.Path, tool: str, source: str, rule: str, column: int | None, severity: str | None
) -> None:
    case = _Case(tool, "basic", ("sample.py",))
    workspace = _prepare_workspace(case, tmp_path)
    target = workspace / "sample.py"
    target.write_text(source, encoding="utf-8")
    records = _run_pyfltr(workspace, tool, case.targets, no_fix=True)
    assert records[-1]["exit"] != 0
    command = _extract_command_record(records, tool)
    assert command is not None and command["status"] == "failed"
    messages = [
        (record["file"], message)
        for record in records
        if record.get("kind") == "diagnostic" and record.get("command") == tool
        for message in record["messages"]
    ]
    assert len(messages) == 1
    file, message = messages[0]
    assert file == "sample.py"
    assert (message["line"], message["rule"], message.get("severity")) == (1, rule, severity)
    if column is not None:
        assert message["col"] == column
    assert target.read_text(encoding="utf-8") == source


def _env_without_github_token() -> dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in ("GITHUB_TOKEN", "GH_TOKEN")}


@pytest.mark.smoke
@pytest.mark.python_independent
@pytest.mark.timeout(300)
@pytest.mark.usefixtures("_disable_faulthandler_timeout")
def test_pinact_passes_pinned_workflow_without_token(tmp_path: pathlib.Path) -> None:
    case = _Case("pinact", "pinact_workspace", (".github/workflows/pinned.yaml",), required_bins=("mise",))
    _ensure_required_bins(case)
    workspace = _prepare_workspace(case, tmp_path)
    target = workspace / ".github" / "workflows" / "pinned.yaml"
    before = target.read_bytes()
    records = _run_pyfltr(workspace, case.tool, case.targets, env=_env_without_github_token())
    record = _extract_command_record(records, "pinact")
    assert record is not None, records
    assert record.get("status") == "succeeded", record
    assert target.read_bytes() == before


@pytest.mark.smoke
@pytest.mark.python_independent
@pytest.mark.timeout(300)
@pytest.mark.usefixtures("_disable_faulthandler_timeout")
def test_pinact_reports_unpinned_actions(tmp_path: pathlib.Path) -> None:
    case = _Case("pinact", "pinact_workspace", (".github/workflows/unpinned.yaml",), required_bins=("mise",))
    _ensure_required_bins(case)
    workspace = _prepare_workspace(case, tmp_path)
    target = workspace / ".github" / "workflows" / "unpinned.yaml"
    before = target.read_bytes()
    records = _run_pyfltr(workspace, case.tool, case.targets, env=_env_without_github_token())
    record = _extract_command_record(records, "pinact")
    assert record is not None, records
    assert record.get("status") == "failed", record
    locations = sorted(
        (diagnostic["file"], message["line"])
        for diagnostic in records
        if diagnostic.get("kind") == "diagnostic" and diagnostic.get("command") == "pinact"
        for message in diagnostic["messages"]
    )
    assert locations == [(".github/workflows/unpinned.yaml", 7), (".github/workflows/unpinned.yaml", 8)]
    assert target.read_bytes() == before


_YAMLLINT_CONFIG = "rules:\n  colons: enable\n  commas: enable\n  truthy:\n    level: warning\n"


_YAMLLINT_BAD_YAML = "a:  1\nb: [1,2]\nc: yes\n"


_YAMLLINT_EXPECTED_MESSAGES = [
    (1, 4, "colons", "error"),
    (2, 7, "commas", "error"),
    (3, 4, "truthy", "warning"),
]


def _prepare_yamllint_workspace(tmp_path: pathlib.Path, *, config_via_args: bool) -> pathlib.Path:
    workspace = tmp_path / "yamllint_workspace"
    workspace.mkdir()
    pyproject = "[tool.pyfltr]\nyamllint = true\nrespect-gitignore = false\n"
    if config_via_args:
        (workspace / "custom-yamllint.yml").write_text(_YAMLLINT_CONFIG, encoding="utf-8")
        pyproject += 'yamllint-args = ["-c", "custom-yamllint.yml"]\n'
    else:
        (workspace / ".yamllint.yml").write_text(_YAMLLINT_CONFIG, encoding="utf-8")
    (workspace / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    (workspace / "bad.yaml").write_text(_YAMLLINT_BAD_YAML, encoding="utf-8")
    return workspace


@pytest.mark.smoke
@pytest.mark.timeout(300)
@pytest.mark.usefixtures("_disable_faulthandler_timeout")
@pytest.mark.parametrize("config_via_args", [False, True], ids=["default-args", "yamllint-args"])
def test_yamllint_reports_violations_as_diagnostics(tmp_path: pathlib.Path, config_via_args: bool) -> None:
    _ensure_required_bins(_Case("yamllint", "yamllint_workspace", ("bad.yaml",), required_bins=("yamllint",)))
    workspace = _prepare_yamllint_workspace(tmp_path, config_via_args=config_via_args)
    env = {**os.environ, "GITHUB_ACTIONS": "true", "GITHUB_WORKFLOW": "ci"}
    records = _run_pyfltr(workspace, "yamllint", ("bad.yaml",), env=env)
    record = _extract_command_record(records, "yamllint")
    assert record is not None, records
    assert record.get("status") == "failed", record
    assert record.get("diagnostics") == len(_YAMLLINT_EXPECTED_MESSAGES), record
    messages = sorted(
        (diagnostic["file"], message["line"], message["col"], message["rule"], message["severity"])
        for diagnostic in records
        if diagnostic.get("kind") == "diagnostic" and diagnostic.get("command") == "yamllint"
        for message in diagnostic["messages"]
    )
    assert messages == [("bad.yaml", *expected) for expected in _YAMLLINT_EXPECTED_MESSAGES]


@pytest.mark.parametrize("filename", ["bad path.yaml", *(["bad:colon.yaml"] if os.name != "nt" else [])])
def test_yamllint_special_path_reaches_jsonl_and_archive(tmp_path: pathlib.Path, filename: str) -> None:
    workspace = _prepare_yamllint_workspace(tmp_path, config_via_args=False)
    (workspace / "bad.yaml").rename(workspace / filename)
    records = _run_pyfltr(workspace, "yamllint", (filename,), no_fix=True, archive=True)
    diagnostics = [item for item in records if item.get("kind") == "diagnostic"]
    assert len(diagnostics) == 1
    assert diagnostics[0]["file"] == filename
    assert [(m["line"], m["col"], m["rule"], m["severity"]) for m in diagnostics[0]["messages"]] == _YAMLLINT_EXPECTED_MESSAGES
    run_id = next(item["run_id"] for item in records if item.get("kind") == "header")
    stored = pyfltr.state.archive.ArchiveStore().read_tool_diagnostics(run_id, "yamllint")
    assert len(stored) == 1
    assert stored[0]["file"] == filename


@pytest.mark.python_independent
def test_taplo_formats_unformatted_file(tmp_path: pathlib.Path) -> None:
    _ensure_required_bins(_Case("taplo", "basic", (), required_bins=("mise",)))
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\ntaplo = true\n", encoding="utf-8")
    target = tmp_path / "target.toml"
    target.write_text("a=1\n", encoding="utf-8")
    statuses = []
    for _ in range(2):
        record = _extract_command_record(_run_pyfltr(tmp_path, "taplo", ("target.toml",)), "taplo")
        assert record is not None
        statuses.append(record["status"])
    assert statuses == ["formatted", "succeeded"]
    assert target.read_text(encoding="utf-8") == "a = 1\n"
    target.write_text("[a\n", encoding="utf-8")
    record = _extract_command_record(_run_pyfltr(tmp_path, "taplo", ("target.toml",)), "taplo")
    assert record is not None and record["status"] == "failed"
