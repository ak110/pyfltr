import importlib.util
import pathlib

import pluggy
import pytest

import pyfltr.pytest_plugins.pyfltr_marker_observer


def test_loads_with_pluggy_before_public_result(monkeypatch: pytest.MonkeyPatch) -> None:
    # 利用者の環境のpluggy 1.3未満には公開名`pluggy.Result`が無い。 pyfltr: allow-comment
    monkeypatch.delattr(pluggy, "Result")
    path = pathlib.Path(pyfltr.pytest_plugins.pyfltr_marker_observer.__file__)
    spec = importlib.util.spec_from_file_location("pyfltr_marker_observer", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)

    spec.loader.exec_module(module)

    assert callable(module.pytest_configure)
