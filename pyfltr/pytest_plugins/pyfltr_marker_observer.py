import collections.abc
import contextlib
import os
import pathlib

import pluggy
import pytest

try:
    from _pytest.mark import MarkMatcher
    from _pytest.mark.expression import Expression
except ImportError:
    Expression = None
    MarkMatcher = None


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> collections.abc.Generator[None, pluggy.Result[object], None]:
    initial = tuple(items)
    outcome = yield
    if outcome.excinfo is not None:
        return
    output = os.environ.get("_PYFLTR_PYTEST_MARK_REPORT")
    expected = os.environ.get("_PYFLTR_PYTEST_DEFAULT_MARK")
    if not output or not expected:
        return
    excluded = False
    if (
        Expression is not None
        and MarkMatcher is not None
        and config.getoption("markexpr", None) == expected
        and not config.getoption("keyword", None)
        and initial
        and not items
    ):
        expression = Expression.compile(expected)
        excluded = all(not expression.evaluate(MarkMatcher.from_markers(item.iter_markers())) for item in initial)
    name = f"{'marked' if excluded else 'other'}-{os.getpid()}"
    with contextlib.suppress(OSError):
        (pathlib.Path(output) / name).touch()
