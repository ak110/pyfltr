import pytest

import pyfltr.config.model


@pytest.mark.parametrize(
    ("value", "expected"),
    [(20, 20.0), (120, 120.0), (0, None), (-1, 20.0), ("30", 20.0), (True, 20.0)],
)
def test_resolve_pytest_impact_timeout(value: object, expected: float | None) -> None:
    assert pyfltr.config.model.resolve_pytest_impact_timeout({"pytest-impact-timeout": value}) == expected
