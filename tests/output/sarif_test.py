import json

import pytest

import pyfltr.config.config
import pyfltr.output.sarif
import pyfltr.parsing.entry
from tests.conftest import make_command_result as _make_result
from tests.conftest import make_error_location as _make_error


def test_build_sarif_basic() -> None:
    errors = [
        _make_error("ruff-check", "src/foo.py", 10, "unused import"),
    ]
    errors[0].rule = "F401"
    errors[0].severity = "error"
    errors[0].rule_url = "https://docs.astral.sh/ruff/rules/F401/"
    result = _make_result(
        "ruff-check", returncode=1, errors=errors, retry_command="pyfltr run --commands ruff-check -- src/foo.py"
    )

    config = pyfltr.config.config.create_default_config()
    sarif = pyfltr.output.sarif.build_sarif([result], config, exit_code=1, commands=["ruff-check"], files=1, run_id="01ABC")

    assert sarif["version"] == "2.1.0"
    assert sarif["$schema"].endswith(".json")
    assert len(sarif["runs"]) == 1
    run = sarif["runs"][0]
    assert run["tool"]["driver"]["name"] == "ruff-check"
    assert run["tool"]["driver"]["rules"] == [{"id": "F401", "helpUri": "https://docs.astral.sh/ruff/rules/F401/"}]
    assert len(run["results"]) == 1
    entry = run["results"][0]
    assert entry["level"] == "error"
    assert entry["message"]["text"] == "unused import"
    assert entry["ruleId"] == "F401"
    assert entry["ruleIndex"] == 0
    loc = entry["locations"][0]["physicalLocation"]
    assert loc["artifactLocation"]["uri"] == "src/foo.py"
    assert loc["region"] == {"startLine": 10}
    assert run["invocations"][0]["commandLine"] == "pyfltr run --commands ruff-check -- src/foo.py"
    assert run["invocations"][0]["executionSuccessful"] is False
    assert sarif["properties"]["pyfltr"]["run_id"] == "01ABC"
    assert sarif["properties"]["pyfltr"]["exit_code"] == 1


def test_build_sarif_severity_mapping() -> None:
    infos = [
        _make_error("tool", "a.py", 1, "e"),
        _make_error("tool", "a.py", 2, "w"),
        _make_error("tool", "a.py", 3, "i"),
    ]
    infos[0].severity = "error"
    infos[1].severity = "warning"
    infos[2].severity = "info"
    result = _make_result("tool", returncode=1, errors=infos)

    config = pyfltr.config.config.create_default_config()
    sarif = pyfltr.output.sarif.build_sarif([result], config, exit_code=1, commands=["tool"], files=1)
    levels = [r["level"] for r in sarif["runs"][0]["results"]]
    assert levels == ["error", "warning", "note"]


def test_build_sarif_no_errors() -> None:
    result = _make_result("mypy", returncode=0)
    config = pyfltr.config.config.create_default_config()
    sarif = pyfltr.output.sarif.build_sarif([result], config, exit_code=0, commands=["mypy"], files=1)
    run = sarif["runs"][0]
    assert run["results"] == []
    assert run["tool"]["driver"]["rules"] == []
    assert run["invocations"][0]["executionSuccessful"] is True
    assert "commandLine" not in run["invocations"][0]


def test_build_sarif_without_rule_url() -> None:
    errors = [_make_error("tool", "a.py", 1, "x")]
    errors[0].rule = "X1"
    errors[0].severity = "warning"
    result = _make_result("tool", returncode=1, errors=errors)
    config = pyfltr.config.config.create_default_config()
    sarif = pyfltr.output.sarif.build_sarif([result], config, exit_code=1, commands=["tool"], files=1)
    rules = sarif["runs"][0]["tool"]["driver"]["rules"]
    assert rules == [{"id": "X1"}]


def test_build_sarif_with_end_position() -> None:
    error = _make_error("ruff-check", "src/foo.py", 10, "unused import", col=3)
    error.end_line = 11
    error.end_col = 7
    result = _make_result("ruff-check", returncode=1, errors=[error])

    config = pyfltr.config.config.create_default_config()
    sarif = pyfltr.output.sarif.build_sarif([result], config, exit_code=1)

    region = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]
    assert region == {"startLine": 10, "startColumn": 3, "endLine": 11, "endColumn": 7}


def test_build_sarif_omits_end_column_when_end_line_is_normalized() -> None:
    output = json.dumps(
        {
            "generalDiagnostics": [
                {
                    "file": "src/a.py",
                    "range": {"start": {"line": 0, "character": 4}, "end": {"line": 2, "character": 0}},
                    "message": "String literal is unterminated",
                    "severity": "error",
                }
            ]
        }
    )
    errors = pyfltr.parsing.entry.parse_errors("pyright", output)
    result = _make_result("pyright", returncode=1, errors=errors)

    config = pyfltr.config.config.create_default_config()
    sarif = pyfltr.output.sarif.build_sarif([result], config, exit_code=1)

    region = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]
    assert region == {"startLine": 1, "startColumn": 5, "endLine": 2}


def test_build_sarif_omits_columns_less_than_one() -> None:
    error = _make_error("tool", "src/foo.py", 10, "bad position", col=0)
    error.end_line = 10
    error.end_col = 0
    result = _make_result("tool", returncode=1, errors=[error])

    config = pyfltr.config.config.create_default_config()
    sarif = pyfltr.output.sarif.build_sarif([result], config, exit_code=1)

    region = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]
    assert region == {"startLine": 10, "endLine": 10}


@pytest.mark.parametrize(
    ("line", "end_line", "expected"),
    [
        (0, None, {"startLine": 1}),
        (0, 0, {"startLine": 1}),
        (5, 3, {"startLine": 5, "startColumn": 2}),
    ],
)
def test_build_sarif_keeps_region_within_schema(line: int, end_line: int | None, expected: dict[str, int]) -> None:
    error = _make_error("pytest", "tests/a_test.py", line, "msg", col=2)
    error.end_line = end_line
    error.end_col = 4 if end_line is not None else None
    result = _make_result("pytest", returncode=1, errors=[error])
    sarif = pyfltr.output.sarif.build_sarif([result], pyfltr.config.config.create_default_config(), exit_code=1)
    assert sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"] == expected


def test_build_sarif_omits_textlint_columns() -> None:
    error = _make_error("textlint", "docs/index.md", 1, "word", col=9)
    error.end_line = 2
    error.end_col = 14
    result = _make_result("textlint", returncode=1, errors=[error])

    config = pyfltr.config.config.create_default_config()
    sarif = pyfltr.output.sarif.build_sarif([result], config, exit_code=1)

    region = sarif["runs"][0]["results"][0]["locations"][0]["physicalLocation"]["region"]
    assert region == {"startLine": 1, "endLine": 2}
