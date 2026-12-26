import pytest

import pyfltr.command.structured_output
import pyfltr.tool_types
import pyfltr.tools


@pytest.mark.parametrize(
    ("command", "before", "expected"),
    [
        (
            ["mise", "exec", "cargo", "--", "cargo", "clippy", "--", "-D", "warnings"],
            "--",
            ["mise", "exec", "cargo", "--", "cargo", "clippy", "--message-format=short", "--", "-D", "warnings"],
        ),
        (["cargo", "deny", "check"], "check", ["cargo", "deny", "--message-format=short", "check"]),
        (["cargo", "clippy"], "--", ["cargo", "clippy", "--message-format=short"]),
    ],
)
def test_apply_structured_output_before_argument(command: list[str], before: str, expected: list[str]) -> None:
    spec = pyfltr.tool_types.StructuredOutputSpec(inject=["--message-format=short"], conflicts=[], before_argument=before)
    assert pyfltr.command.structured_output.apply_structured_output(command, spec) == expected


@pytest.mark.parametrize(
    ("arguments", "remaining"),
    [
        (["--format", "text"], []),
        (["--format=text"], []),
        (["-f", "gcc"], []),
        (["-fgcc"], []),
        (["--format-extra", "--formatter=x", "--fix", "-c", "f"], ["--format-extra", "--formatter=x", "--fix", "-c", "f"]),
    ],
)
def test_apply_structured_output_removes_only_conflicting_options(arguments: list[str], remaining: list[str]) -> None:
    spec = pyfltr.tool_types.StructuredOutputSpec(inject=["--format=json"], conflicts=["--format", "-f"])
    result = pyfltr.command.structured_output.apply_structured_output(["tool", *arguments], spec)
    assert result == ["tool", *remaining, "--format=json"]


@pytest.mark.parametrize(
    ("command", "arguments", "remaining"),
    [
        ("shellcheck", ["--format=gcc", "a.sh"], ["a.sh"]),
        ("shellcheck", ["--format", "gcc", "a.sh"], ["a.sh"]),
        ("pylint", ["-f", "text", "a.py"], ["a.py"]),
        ("pylint", ["-ftext", "a.py"], ["a.py"]),
        ("textlint", ["-f", "unix", "a.md"], ["a.md"]),
        ("eslint", ["-f", "unix", "a.js"], ["a.js"]),
        ("gitleaks", ["dir", "--redact", "subdir"], ["dir", "subdir"]),
        ("gitleaks", ["dir", "--redact=50", "subdir"], ["dir", "subdir"]),
        ("gitleaks", ["dir", "--report-path", "-", "subdir"], ["dir", "subdir"]),
        ("pyright", ["--outputjson", "src"], ["src"]),
        ("arid", ["--json", "src"], ["src"]),
    ],
)
def test_builtin_structured_output_replaces_user_format(command: str, arguments: list[str], remaining: list[str]) -> None:
    structured_output = pyfltr.tools.BUILTIN_COMMANDS[command].structured_output
    assert structured_output is not None
    spec = structured_output[1]
    result = pyfltr.command.structured_output.apply_structured_output([command, *arguments], spec)
    assert result == [command, *remaining, *spec.inject]
