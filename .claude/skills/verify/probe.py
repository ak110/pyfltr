"""隔離したプロジェクトでCLIを実プロセスとして操作する。"""

import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile

import tomlkit

import pyfltr
import pyfltr.command.mypy_cache


def cli(project: pathlib.Path, evidence: pathlib.Path, env: dict[str, str], *args: str) -> str:
    """CLIの出力と終了コードを保存する。"""
    result = subprocess.run(
        [sys.executable, "-m", "pyfltr", *args],
        cwd=project,
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    (evidence / f"{args[0]}.json").write_text(
        json.dumps({"args": args, "exit": result.returncode, "stdout": result.stdout, "stderr": result.stderr}),
        encoding="utf-8",
    )
    result.check_returncode()
    return result.stdout


def exercise(project: pathlib.Path, evidence: pathlib.Path, env: dict[str, str], operation: str) -> None:
    """入力を作り、操作結果をファイルの状態と照合する。"""
    sample = project / "sample.txt"
    sample.write_text("before\n", encoding="utf-8")
    (project / "check.py").write_text(
        "from pathlib import Path\nPath('checked').write_text(Path('sample.txt').read_text())\n",
        encoding="utf-8",
    )
    config = {
        "tool": {
            "pyfltr": {
                "custom-commands": {
                    "probe": {
                        "type": "linter",
                        "path": sys.executable,
                        "args": ["check.py"],
                        "targets": "*.txt",
                        "fast": True,
                        "pass-filenames": False,
                    }
                }
            }
        }
    }
    (project / "pyproject.toml").write_text(tomlkit.dumps(config), encoding="utf-8")
    expected = "before\n"
    observed = sample
    if operation in {"run", "ci", "fast"}:
        cli(project, evidence, env, operation, "sample.txt", "--commands=probe", "--no-cache", "--output-format=jsonl")
        observed = project / "checked"
    elif operation == "grep":
        cli(project, evidence, env, "grep", "before", "sample.txt", "--output-format=jsonl")
        if "before" not in json.loads((evidence / "grep.json").read_text(encoding="utf-8"))["stdout"]:
            raise RuntimeError("grep match missing")
    elif operation == "replace":
        cli(project, evidence, env, "replace", "before", "after", "sample.txt", "--output-format=jsonl")
        expected = "after\n"
    actual = observed.read_text(encoding="utf-8")
    (evidence / "observed.txt").write_text(actual, encoding="utf-8")
    if actual != expected:
        raise RuntimeError(f"{observed.name}: {actual!r} != {expected!r}")


def exercise_mypy(project: pathlib.Path, evidence: pathlib.Path, env: dict[str, str]) -> None:
    (project / "sample.py").write_text("value: int = 1\n", encoding="utf-8")
    (project / "mypy.ini").write_text("[mypy]\n", encoding="utf-8")
    (project / "pyproject.toml").write_text(
        '[tool.pyfltr]\nmypy = true\nmypy-runner = "direct"\nmypy-extend-args = ["--config-file=mypy.ini"]\n',
        encoding="utf-8",
    )
    env["PATH"] = f"{pathlib.Path(sys.executable).parent}{os.pathsep}{env.get('PATH', '')}"
    cache = pathlib.Path(env["MYPY_CACHE_DIR"])
    lock = pyfltr.command.mypy_cache.cache_lock_path(cache)
    try:
        stdout = cli(
            project,
            evidence,
            env,
            "run",
            "sample.py",
            "--commands=mypy",
            "--no-cache",
            "--no-quiet",
            "--output-format=jsonl",
        )
        commands = [record for line in stdout.splitlines() if (record := json.loads(line)).get("kind") == "command"]
    finally:
        (evidence / "mypy-lock.json").write_text(
            json.dumps(
                {"path": str(lock), "created": lock.is_file(), "inside_project": lock.resolve().is_relative_to(project)}
            ),
            encoding="utf-8",
        )
    if not any(command.get("command") == "mypy" and command.get("status") == "succeeded" for command in commands):
        raise RuntimeError("mypyの成功を確認できない。CLIの実行結果を確認する。")
    files = sorted(
        path.relative_to(cache).as_posix()
        for path in cache.rglob("*")
        if path.is_file() and not path.is_relative_to(lock.parent)
    )
    (evidence / "mypy-cache.json").write_text(json.dumps(files), encoding="utf-8")
    if not files or not lock.is_file() or not lock.resolve().is_relative_to(project):
        raise RuntimeError("実行後に一時プロジェクトのmypyキャッシュが見つからない。CLIの実行結果を確認する。")


def main() -> None:
    """新規の証拠ディレクトリを確保し、一時プロジェクトを後始末する。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["run", "ci", "fast", "grep", "replace", "mypy"])
    parser.add_argument("evidence", type=pathlib.Path)
    args = parser.parse_args()
    evidence = args.evidence.resolve()
    repo = pathlib.Path(__file__).resolve().parents[3]
    module = pathlib.Path(pyfltr.__file__).resolve()
    if module != repo / "pyfltr" / "__init__.py":
        raise RuntimeError(f"Wrong pyfltr: {module}")
    evidence.mkdir()
    with tempfile.TemporaryDirectory(dir=evidence.parent, prefix="pyfltr-verify-") as directory:
        project = pathlib.Path(directory)
        env = {
            **os.environ,
            "MYPY_CACHE_DIR": str(project / "mypy-cache"),
            "PYFLTR_CACHE_DIR": str(project / "cache"),
            "PYFLTR_GLOBAL_CONFIG": str(project / "global.toml"),
            "PYTHONPATH": str(repo),
            "PYTHONIOENCODING": "utf-8",
        }
        (project / "global.toml").touch()
        state = {key: env[key] for key in ("MYPY_CACHE_DIR", "PYFLTR_CACHE_DIR", "PYFLTR_GLOBAL_CONFIG", "PYTHONPATH")}
        (evidence / "state.json").write_text(json.dumps({"module": str(module), **state}), encoding="utf-8")
        cli(project, evidence, env, "--version")
        if args.operation == "mypy":
            exercise_mypy(project, evidence, env)
        else:
            exercise(project, evidence, env, args.operation)
    if project.exists():
        raise RuntimeError(f"Cleanup failed: {project}")
    (evidence / "cleanup.txt").write_text(f"removed: {project}\n", encoding="utf-8")
    print(evidence)


if __name__ == "__main__":
    main()
