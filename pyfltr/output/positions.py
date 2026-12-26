from __future__ import annotations

import typing

import pyfltr.diagnostics

if typing.TYPE_CHECKING:
    import pyfltr.parsing.entry


def publishable_lines(error: pyfltr.diagnostics.ErrorLocation) -> tuple[int, int | None]:
    begin = max(error.line, 1)
    return begin, error.end_line if error.end_line is not None and error.end_line >= begin else None


def is_publishable_column(error: pyfltr.diagnostics.ErrorLocation, col: int | None) -> bool:
    return col is not None and col >= 1 and error.line >= 1 and error.command != "textlint"
