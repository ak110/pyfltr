import json
import pathlib
import sys

import pytest

import pyfltr.cli.main
import pyfltr.command.targets


@pytest.mark.parametrize("custom_command", [False, True])
def test_relative_work_dir_preserves_changed_target(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], custom_command: bool
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    config = "[tool.pyfltr]\nruff-check = true\n"
    if custom_command:
        config += '\n[tool.pyfltr.custom-commands.extra]\ntype = "linter"\npath = "unused-extra"\n'
    (project / "pyproject.toml").write_text(config, encoding="utf-8")
    (project / "sample.py").write_text("value = 1\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(pyfltr.command.targets, "_get_changed_files", lambda *_args, **_kwargs: ["sample.py"])

    assert (
        pyfltr.cli.main.run(
            [
                "run",
                "--work-dir=project",
                "project/sample.py",
                "--changed-since=HEAD",
                "--commands=ruff-check",
                "--no-fix",
                "--no-cache",
                "--no-archive",
                "--output-format=jsonl",
                "--no-quiet",
            ]
        )
        == 0
    )
    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    command = next(record for record in records if record["kind"] == "command")
    assert command["status"] == "succeeded"
    assert command["files"] == 1
    summary = next(record for record in records if record["kind"] == "summary")
    assert summary["files_reached"] == 1
    assert summary["completed_commands"] == ["ruff-check"]


@pytest.mark.parametrize("mode", ["run", "ci", "fast", "run-for-agent"])
def test_custom_cli_arguments_use_effective_work_dir(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    config = (
        '[tool.pyfltr.custom-commands.probe-check]\ntype = "linter"\n'
        f"path = {json.dumps(sys.executable)}\n"
        'args = ["probe.py", "configured"]\ntargets = "*.txt"\nfast = true\npass-filenames = false\n'
    )
    (project / "pyproject.toml").write_text(config, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(config.replace("probe-check", "caller-only"), encoding="utf-8")
    (project / "probe.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "Path('received.json').write_text(json.dumps(sys.argv[1:]), encoding='utf-8')\n",
        encoding="utf-8",
    )
    (project / "sample.txt").write_text("example\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    cli = [
        mode,
        "--work-dir=project",
        "--commands=probe-check",
        "--no-cache",
        "--no-archive",
    ]
    received = project / "received.json"
    assert pyfltr.cli.main.run([*cli, "project/sample.txt"]) == 0
    assert json.loads(received.read_text(encoding="utf-8")) == ["configured"]

    assert pyfltr.cli.main.run([mode, "--probe-check-args", "one 'two words'", *cli[1:], "--", "project/sample.txt"]) == 0
    assert json.loads(received.read_text(encoding="utf-8")) == ["configured", "one", "two words"]
    received.unlink()

    for extra, expected in (
        ("one two", ["one", "two"]),
        ("--jobs=2 --threshold=42", ["--jobs=2", "--threshold=42"]),
    ):
        assert pyfltr.cli.main.run([*cli, f"--probe-check-args={extra}", "project/sample.txt"]) == 0
        assert json.loads(received.read_text(encoding="utf-8")) == ["configured", *expected]
        received.unlink()

    for option in ("--caller-only-args=one two", "--probe-check-arg=--jobs=2 --threshold=42"):
        with pytest.raises(SystemExit) as exc:
            pyfltr.cli.main.run([*cli, "--probe-check-args=valid", option])
        assert exc.value.code == 2
        assert option in capsys.readouterr().err
        assert not received.exists()

    assert pyfltr.cli.main.run([*cli, "--plan", "--ty-args=--python-version 3.12", "project/sample.txt"]) == 0
    assert not received.exists()
    with pytest.raises(SystemExit) as exc:
        pyfltr.cli.main.run([*cli, "--plan", "--probe-check-args=one two", "project/sample.txt"])
    assert exc.value.code == 2
    assert "--probe-check-args" in capsys.readouterr().err
    assert not received.exists()

    literal = "--literal=two words.txt"
    (project / literal).write_text("example\n", encoding="utf-8")
    monkeypatch.chdir(project)
    assert pyfltr.cli.main.run([mode, *cli[2:], "--probe-check-args=", "--", literal]) == 0
    assert json.loads(received.read_text(encoding="utf-8")) == ["configured"]
