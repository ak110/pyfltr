import pathlib

import pytest

import pyfltr.command.verification_evidence as evidence


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "-k passing"\n'),
        ("pyproject.toml", '[tool.pytest]\naddopts = ["-k", "passing"]\n'),
        ("pytest.toml", '[pytest]\naddopts = ["-m", "fast"]\n'),
        (".pytest.toml", '[pytest]\naddopts = ["--collect-only"]\n'),
        ("pytest.ini", "[pytest]\naddopts = -k passing\n"),
        (".pytest.ini", "[pytest]\naddopts = --deselect=a_test.py::test_must_fail\n"),
        ("tox.ini", "[pytest]\naddopts = --ignore=a_test.py\n"),
        ("setup.cfg", "[tool:pytest]\naddopts = -m fast\n"),
    ],
)
def test_pytest_configuration_with_unconfirmed_scope(tmp_path: pathlib.Path, name: str, content: str) -> None:
    (tmp_path / name).write_text(content, encoding="utf-8")
    assert evidence.pytest_config_options(tmp_path, [tmp_path / "a_test.py"]) == evidence.PytestOptions(False)


def test_pytest_configuration_neutral_options_and_precedence(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pytest.ini").write_text(
        "[pytest]\naddopts = --basetemp=area -n 4 --maxfail=5 --ignore=ignored -p no:cacheprovider --showlocals\n",
        encoding="utf-8",
    )
    config = evidence.pytest_config_options(tmp_path, [tmp_path / "selected_test.py"])
    environment = evidence.pytest_options_from_text("-n 3 --maxfail=3", cwd=tmp_path)
    command = evidence.pytest_options_from_text("--maxfail=1", cwd=tmp_path)
    assert config == evidence.PytestOptions(True, str(tmp_path / "area"), 4, 5)
    assert evidence.merge_pytest_options(config, environment, command) == evidence.PytestOptions(
        True, str(tmp_path / "area"), 3, 1
    )
    assert evidence.merge_pytest_options(config, evidence.PytestOptions(False), command) == evidence.PytestOptions(False)


def test_different_config_candidates_do_not_confirm_settings(tmp_path: pathlib.Path) -> None:
    project = tmp_path / "sub"
    project.mkdir()
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = --basetemp=area\n", encoding="utf-8")
    (project / ".pytest.ini").touch()
    assert evidence.pytest_config_options(project, [project / "a_test.py"]) == evidence.PytestOptions(False)


def test_ini_defaults_do_not_inject_settings(tmp_path: pathlib.Path) -> None:
    (tmp_path / "pytest.ini").write_text("[DEFAULT]\naddopts = -n 4\n[pytest]\n", encoding="utf-8")
    assert evidence.pytest_config_options(tmp_path, [tmp_path / "selected_test.py"]) == evidence.PytestOptions(True)


@pytest.mark.parametrize("name", ["pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini"])
def test_empty_dedicated_config_cannot_confirm_competing_settings(tmp_path: pathlib.Path, name: str) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\naddopts = "--basetemp=unused -n 4 --maxfail=5"\n', encoding="utf-8"
    )
    files = [tmp_path / "a_test.py"]
    assert evidence.pytest_config_options(tmp_path, files) == evidence.PytestOptions(True, str(tmp_path / "unused"), 4, 5)

    (tmp_path / name).touch()
    assert evidence.pytest_config_options(tmp_path, files) == evidence.PytestOptions(False)


@pytest.mark.parametrize("name", ["tox.ini", "setup.cfg", "pyproject.toml"])
def test_generic_file_without_pytest_config_does_not_hide_dedicated_settings(tmp_path: pathlib.Path, name: str) -> None:
    (tmp_path / name).touch()
    (tmp_path / "pytest.ini").write_text("[pytest]\naddopts = --maxfail=2\n", encoding="utf-8")
    assert evidence.pytest_config_options(tmp_path, [tmp_path / "a_test.py"]) == evidence.PytestOptions(True, maxfail=2)
