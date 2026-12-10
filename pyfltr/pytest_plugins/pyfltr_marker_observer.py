import collections.abc
import contextlib
import os
import pathlib
import types

import pluggy
import pytest

try:
    import _pytest.mark as _imported_pytest_mark
except ImportError:
    pytest_mark: types.ModuleType | None = None
else:
    pytest_mark = _imported_pytest_mark


class _MarkerObserver:
    def __init__(self, output: pathlib.Path, expected: str) -> None:
        self.output = output
        self.expected = expected
        self.collected: list[pytest.Item] = []

    def pytest_itemcollected(self, item: pytest.Item) -> None:
        self.collected.append(item)

    @pytest.hookimpl(hookwrapper=True, tryfirst=True)
    def pytest_collection_modifyitems(
        self, config: pytest.Config, items: list[pytest.Item]
    ) -> collections.abc.Generator[None, pluggy.Result[object], None]:
        deselect = getattr(pytest_mark, "deselect_by_mark", None)
        if deselect is None or config.getoption("markexpr", None) != self.expected:
            yield
            self._report(excluded=False)
            return
        excluded = False

        def observe(candidates: list[pytest.Item], active_config: pytest.Config) -> None:
            nonlocal excluded
            complete = active_config is config and bool(self.collected) and candidates == self.collected
            deselect(candidates, active_config)
            if complete and not candidates:
                excluded = True

        # pytestの選別を置き換えず、マーカーで除外した瞬間だけを観測する。 pyfltr: allow-comment
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(pytest_mark, "deselect_by_mark", observe)
            outcome = yield
        self._report(excluded=outcome.excinfo is None and excluded and not items)

    def _report(self, *, excluded: bool) -> None:
        name = f"{'marked' if excluded else 'other'}-{os.getpid()}"
        with contextlib.suppress(OSError):
            (self.output / name).touch()


def pytest_configure(config: pytest.Config) -> None:
    output = os.environ.get("_PYFLTR_PYTEST_MARK_REPORT")
    expected = os.environ.get("_PYFLTR_PYTEST_DEFAULT_MARK")
    if output and expected:
        config.pluginmanager.register(_MarkerObserver(pathlib.Path(output), expected))
