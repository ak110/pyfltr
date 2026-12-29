import collections.abc
import json
import os
import pathlib
import shutil
import sys
import typing

import pytest
import textual.app

import pyfltr.cli.main
import pyfltr.output.ui

_CHECKER = """
import json, pathlib, sys
files = [arg for arg in sys.argv[1:] if arg.endswith(".txt")]
with open("received.jsonl", "a", encoding="utf-8") as stream:
    stream.write(json.dumps(sys.argv[1:]) + "\\n")
bad = [file for file in files if "bad" in pathlib.Path(file).read_text(encoding="utf-8")]
sys.stderr.write("".join(f"{file}:1: bad value\\n" for file in bad))
sys.exit(bool(bad))
"""


@pytest.fixture(name="project")
def _project(tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch) -> pathlib.Path:
    (tmp_path / "checker.py").write_text(_CHECKER, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\n[tool.pyfltr.custom-commands.checker]\n"
        f'type = "linter"\npath = {json.dumps(sys.executable)}\nargs = ["checker.py"]\nfix-args = ["--fix"]\n'
        "targets = \"*.txt\"\nerror-pattern = '^(?P<file>[^:]+):(?P<line>\\d+): (?P<message>.+)$'\n",
        encoding="utf-8",
    )
    (tmp_path / "a.txt").write_text("bad\n", encoding="utf-8")
    (tmp_path / "b.txt").write_text("ok\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _received(project: pathlib.Path) -> list[list[str]]:
    path = project / "received.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.unlink()
    return [json.loads(line) for line in lines]


def _run(capsys: pytest.CaptureFixture[str], *args: str) -> tuple[int, list[dict[str, typing.Any]]]:
    returncode = pyfltr.cli.main.run([*args, "--commands=checker", "--output-format=jsonl"])
    return returncode, [json.loads(line) for line in capsys.readouterr().out.splitlines()]


@pytest.mark.parametrize("absolute", [False, True])
def test_custom_mise_runs_directly_and_reports_version(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, absolute: bool
) -> None:
    shims = project / "mise" / "shims"
    shims.mkdir(parents=True)
    monkeypatch.setenv("PATH", str(shims))
    if os.name == "nt":
        executable = shims / "mise.cmd"
        executable.write_text("@echo %*>>received.txt\n@echo 1.2.3\n", encoding="utf-8")
    else:
        executable = shims / "mise"
        executable.write_text('#!/bin/sh\necho "$@" >>received.txt\necho 1.2.3\n', encoding="utf-8")
        executable.chmod(0o755)
    path = str(executable) if absolute else "mise"
    (project / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\n[tool.pyfltr.custom-commands.checker]\n"
        f'type = "linter"\npath = {json.dumps(path)}\nargs = ["run", "lint"]\npass-filenames = false\n',
        encoding="utf-8",
    )

    assert _run(capsys, "run", "checker.py", "--no-cache", "--no-fix")[0] == 0
    assert pyfltr.cli.main.run(["command-info", "checker", "--check", "--output-format=json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["check_passed"]
    assert info["check_effective_runner"] == "direct"
    assert info["check_commandline"] == [path, "run", "lint"]
    assert info["check_installed_version"] == "1.2.3"
    assert (project / "received.txt").read_text(encoding="utf-8").splitlines() == ["run lint", "--version"]


def test_failure_is_reported_and_only_failed_file_is_checked_again(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    returncode, records = _run(capsys, "ci")
    assert returncode == 1
    assert records[-1]["exit"] == 1
    diagnostics = [record for record in records if record["kind"] == "diagnostic"]
    assert [(item["file"], item["messages"][0]["line"], item["messages"][0]["msg"]) for item in diagnostics] == [
        ("a.txt", 1, "bad value")
    ]
    assert _received(project) == [["a.txt", "b.txt"]]

    (project / "a.txt").write_text("ok\n", encoding="utf-8")
    returncode, records = _run(capsys, "ci", "--only-failed")
    assert returncode == 0
    assert records[-1]["exit"] == 0
    assert _received(project) == [["a.txt"]]


def test_ui_fixes_and_checks_only_failed_file(
    project: pathlib.Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert _run(capsys, "ci")[0] == 1
    _received(project)
    (project / "a.txt").write_text("ok\n", encoding="utf-8")

    def run_headless(app: pyfltr.output.ui.UIApp) -> None:
        textual.app.App.run(app, headless=True)

    monkeypatch.setattr(pyfltr.output.ui.UIApp, "run", run_headless)
    assert pyfltr.cli.main.run(["run", "--ui", "--only-failed", "--commands=checker"]) == 0
    assert _received(project) == [["--fix", "a.txt"], ["a.txt"]]


def test_changed_since_uses_repository_of_work_dir(
    project: pathlib.Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path_factory: pytest.TempPathFactory,
    commit_initial_snapshot: collections.abc.Callable[[], None],
) -> None:
    commit_initial_snapshot()
    (project / "b.txt").write_text("changed\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path_factory.mktemp("caller"))

    returncode, _ = _run(capsys, "ci", "--work-dir", str(project), "--changed-since=HEAD")

    assert returncode == 0
    assert _received(project) == [["b.txt"]]


@pytest.mark.parametrize("command", ["pre-commit", "prek"])
def test_hooks_skip_pyfltr_itself(project: pathlib.Path, monkeypatch: pytest.MonkeyPatch, command: str) -> None:
    monkeypatch.delenv("PRE_COMMIT", raising=False)
    monkeypatch.setenv("SKIP", "user-hook")
    (project / "hooks.py").write_text(
        "import os, pathlib\npathlib.Path('skip.txt').write_text(os.environ.get('SKIP', ''))\n", encoding="utf-8"
    )
    (project / ".pre-commit-config.yaml").write_text(
        "repos:\n- repo: local\n  hooks:\n"
        "  - id: self-check\n    entry: uv run --frozen pyfltr fast\n  - id: other\n    entry: other\n",
        encoding="utf-8",
    )
    (project / "pyproject.toml").write_text(
        f"[tool.pyfltr]\nrespect-gitignore = false\n{command} = true\n{command}-path = {json.dumps(sys.executable)}\n"
        f'{command}-args = ["hooks.py"]\n',
        encoding="utf-8",
    )

    assert pyfltr.cli.main.run(["ci", f"--commands={command}"]) == 0

    assert (project / "skip.txt").read_text() == "user-hook,self-check"


def _textlint_launches(root: pathlib.Path) -> int:
    path = root / "launched.txt"
    return len(path.read_text(encoding="utf-8").splitlines()) if path.exists() else 0


def test_failed_result_is_not_reused_from_cache(
    tmp_path: pathlib.Path,
    cacheable_textlint: collections.abc.Callable[[pathlib.Path], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = tmp_path / "lint.py"
    script.write_text(
        "import pathlib, sys\n"
        "with open('launched.txt', 'a', encoding='utf-8') as stream:\n    stream.write('x\\n')\n"
        "print('[]')\nsys.exit(pathlib.Path('fail').exists())\n",
        encoding="utf-8",
    )
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pyfltr]\nrespect-gitignore = false\n" + cacheable_textlint(script), encoding="utf-8"
    )
    (tmp_path / "a.md").write_text("text\n", encoding="utf-8")
    (tmp_path / "fail").touch()
    monkeypatch.chdir(tmp_path)
    args = ["ci", "--commands=textlint"]

    assert pyfltr.cli.main.run(args) == 1
    (tmp_path / "fail").unlink()
    assert pyfltr.cli.main.run(args) == 0
    assert _textlint_launches(tmp_path) == 2
    assert pyfltr.cli.main.run(args) == 0
    assert _textlint_launches(tmp_path) == 2


def test_subproject_cache_follows_injected_root_config(
    tmp_path: pathlib.Path,
    cacheable_textlint: collections.abc.Callable[[pathlib.Path], str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = tmp_path / "lint.py"
    script.write_text(
        "with open('launched.txt', 'a', encoding='utf-8') as stream:\n    stream.write('x\\n')\nprint('[]')\n",
        encoding="utf-8",
    )
    cacheable_textlint(script)
    (tmp_path / "pyproject.toml").write_text("[tool.pyfltr]\nrespect-gitignore = false\ntextlint = true\n", encoding="utf-8")
    member = tmp_path / "member"
    (tmp_path / "other").mkdir()
    shutil.copytree(tmp_path / "node_modules", member / "node_modules")
    (member / "a.md").write_text("text\n", encoding="utf-8")
    executable = member / "node_modules" / ".bin" / ("textlint.cmd" if os.name == "nt" else "textlint")
    (member / "pyproject.toml").write_text(
        f"[tool.pyfltr]\ntextlint = true\ntextlint-path = {json.dumps(str(executable))}\n", encoding="utf-8"
    )
    (tmp_path / "other" / "pyproject.toml").write_text("[tool.pyfltr]\ntextlint = false\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    args = ["ci", "--commands=textlint", "member/a.md", "other"]

    for expected in (1, 1):
        assert pyfltr.cli.main.run(args) == 0
        assert _textlint_launches(member) == expected
    (tmp_path / ".textlintrc.json").write_text('{"rules":{"example":{"max":1}}}', encoding="utf-8")
    assert pyfltr.cli.main.run(args) == 0
    assert _textlint_launches(member) == 2


@pytest.mark.parametrize("source", ["cli", "config"])
def test_textlint_cache_follows_excluded_fence_headings(
    tmp_path: pathlib.Path,
    cacheable_textlint: collections.abc.Callable[[pathlib.Path], str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source: str,
) -> None:
    script = tmp_path / "lint.py"
    script.write_text(
        """import json, pathlib, sys
path = pathlib.Path(sys.argv[-1]).resolve()
lines = path.read_text(encoding="utf-8").splitlines()
messages = [{"line": i, "column": 1, "message": "bad value", "ruleId": "example"}
            for i, line in enumerate(lines, 1) if line == "bad"]
print(json.dumps([{"filePath": str(path), "messages": messages}]))
sys.exit(bool(messages))
""",
        encoding="utf-8",
    )
    config = "[tool.pyfltr]\nrespect-gitignore = false\n" + cacheable_textlint(script)
    (tmp_path / "a.md").write_text("## A\n```\nbad\n```\n## B\n```\nok\n```\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)

    def check(headings: list[str], *extra: str) -> list[dict[str, typing.Any]]:
        args = ["run", "a.md", "--commands=textlint", "--no-fix", "--output-format=jsonl", *extra]
        settings = config
        if source == "cli":
            args.extend(f"--exclude-fence-under={heading}" for heading in headings)
        else:
            settings += f"exclude-fence-under = {json.dumps(headings)}\n"
        (tmp_path / "pyproject.toml").write_text(settings, encoding="utf-8")
        assert pyfltr.cli.main.run(args) == (0 if "## A" in headings else 1)
        return [json.loads(line) for line in capsys.readouterr().out.splitlines()]

    check(["## A"])
    assert any(record.get("cached") for record in check(["## A"]))
    for headings in (["## B"], []):
        for records in (check(headings), check(headings, "--no-cache")):
            assert [
                (record["file"], message["line"], message["msg"])
                for record in records
                if record["kind"] == "diagnostic"
                for message in record["messages"]
            ] == [("a.md", 3, "bad value")]
