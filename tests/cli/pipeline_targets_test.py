import pathlib

import pytest

import pyfltr.cli.pipeline_targets
import pyfltr.command.core_
import pyfltr.config.config
import pyfltr.run_options


@pytest.mark.parametrize(
    ("targets", "effective", "expected"),
    [
        (["inside/a.py"], ["inside/a.py"], True),
        (["inside/a.py"], [], True),
        ([], ["inside/a.py"], False),
        (["inside"], ["inside/a.py"], False),
        (["inside/a.py"] * 9, ["inside/a.py"], False),
        (["inside/a.py"], ["inside/b.py"], False),
        (["../outside.py"], ["../outside.py"], False),
    ],
)
def test_short_static_only_applies_to_explicit_small_file_sets(
    tmp_path: pathlib.Path, targets: list[str], effective: list[str], expected: bool
) -> None:
    project = tmp_path / "project"
    (project / "inside").mkdir(parents=True)
    for name in ("inside/a.py", "inside/b.py", "../outside.py"):
        (project / name).touch()
    options = pyfltr.run_options.RunOptions(targets=list(map(pathlib.Path, targets)), short_static="comment-check")
    context = pyfltr.command.core_.ExecutionBaseContext(
        pyfltr.config.config.load_config(),
        list(map(pathlib.Path, effective)),
        cache_store=None,
        cache_run_id=None,
        start_cwd=project,
    )

    assert pyfltr.cli.pipeline_targets.is_short_static_scope(options, context) is expected
    commands = pyfltr.cli.pipeline_targets.short_static_commands(options, context)
    assert commands == (frozenset({"comment-check"}) if expected else frozenset())
