import pathlib
import re

import pytest

import pyfltr.grep_.replacer


def test_apply_replace_skips_byte_offset_scan_when_unmatched(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "unmatched.txt"
    original = "日本語のみ\r\n".encode("cp932")
    target.write_bytes(original)

    def _fail(_body: bytes, _codec: str) -> list[int]:
        raise AssertionError("_build_byte_offsets should not run for unmatched files")

    monkeypatch.setattr(pyfltr.grep_.replacer, "_build_byte_offsets", _fail)

    result = pyfltr.grep_.replacer.apply_replace_to_file(target, re.compile("foo"), "bar", encoding="utf-8")

    assert result.count == 0
    assert result.before_bytes == original
    assert result.after_bytes == original
    assert not result.records


def test_apply_block_replace_skips_byte_offset_scan_when_unmatched(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = tmp_path / "unmatched.txt"
    original = b"foo\r\nother\r\n"
    target.write_bytes(original)

    def _fail(_body: bytes, _codec: str) -> list[int]:
        raise AssertionError("_build_byte_offsets should not run for unmatched files")

    monkeypatch.setattr(pyfltr.grep_.replacer, "_build_byte_offsets", _fail)

    result = pyfltr.grep_.replacer.apply_block_replace_to_file(
        target,
        re.compile("foo"),
        "bar",
        re.compile("ANCHOR"),
        before_context=0,
        after_context=0,
        encoding="utf-8",
    )

    assert result.count == 0
    assert result.before_bytes == original
    assert result.after_bytes == original
    assert not result.records
