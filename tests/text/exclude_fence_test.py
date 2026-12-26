import pathlib

import pytest

import pyfltr.parsing.entry
import pyfltr.text.exclude_fence
import pyfltr.text.fences


def test_mask_fenced_blocks_under_heading_masks_inner_lines_only() -> None:
    text = "## 背景\n\n```text\n長い原文です。\nsecond line\n```\n"

    masked = pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, ["## 背景"])

    assert masked == "## 背景\n\n```text\n\n\n```\n"
    assert masked.count("\n") == text.count("\n")


def test_mask_fenced_blocks_under_heading_keeps_other_sections() -> None:
    text = "## 対象外\n\n```\nkeep\n```\n\n## 背景\n\n```\nmask\n```\n"

    masked = pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, ["## 背景"])

    assert "keep" in masked
    assert "mask" not in masked
    assert masked.count("\n") == text.count("\n")


def test_mask_fenced_blocks_under_heading_accepts_multiple_headings_until_eof() -> None:
    text = "## 背景\n\n~~~\nfirst\n~~~\n\n## 詳細\n\n````python\nsecond\n````\n"

    masked = pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, ["## 背景", "## 詳細"])

    assert "first" not in masked
    assert "second" not in masked
    assert masked.count("\n") == text.count("\n")


def test_mask_fenced_blocks_under_heading_returns_original_for_empty_or_missing_input() -> None:
    text = "## 背景\n\n```\nkeep\n```\n"

    assert pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, []) == text
    assert pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, ["## 不在"]) == text
    assert pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings("", ["## 背景"]) == ""


def test_mask_fenced_blocks_under_heading_produces_empty_lines() -> None:
    long_line = "あ" * 200
    text = f"## 背景\n\n```text\n{long_line}\n```\n"

    masked = pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, ["## 背景"])

    assert masked == "## 背景\n\n```text\n\n```\n"
    for masked_line in masked.splitlines():
        assert len(masked_line) <= 127 or masked_line.startswith("`")


def test_mask_fenced_blocks_under_heading_uses_short_space_for_unclosed_eof() -> None:
    text = "## 背景\n\n```text\n" + "あ" * 200

    masked = pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, ["## 背景"])

    assert masked.count("\n") == text.count("\n")
    assert "あ" not in masked
    assert masked.splitlines()[-1] == " "


def test_markdownlint_diagnostic_file_is_restored_from_temporary_path(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
) -> None:
    work_dir = tmp_path / "work"
    work_dir.mkdir()
    original_path = tmp_path / "sample.md"
    temporary_path = tmp_path / "masked" / "sample.md"
    relative_temporary_path = pathlib.Path("..", "masked", "sample.md")
    monkeypatch.chdir(work_dir)

    output = (
        f"{relative_temporary_path}:3 error MD001/heading-increment Heading levels should only increment by one level at a time"
    )
    errors = pyfltr.parsing.entry.parse_errors(
        "markdownlint",
        output,
        file_path_remap={str(temporary_path): str(original_path)},
    )

    assert len(errors) == 1
    assert errors[0].file == original_path.as_posix()
    assert errors[0].rule == "MD001"


@pytest.mark.parametrize(("opening", "closing"), [("```markdown", "```"), ("~~~", "  ~~~"), ("  ```", "```")])
def test_mask_fenced_blocks_ignores_headings_inside_other_sections(opening: str, closing: str) -> None:
    text = f"## 対象外\n\n{opening}\n## 背景\n{closing}\n\n本文。\n\n## 背景\n\n```\nmask\n```\n\n後の本文。\n"

    masked = pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, ["## 背景"])

    assert masked == text.replace("mask\n", "\n")


def test_mask_fenced_blocks_does_not_open_at_inline_code() -> None:
    text = "## 対象外\n\n```code``` の説明。\n\n## 背景\n\n```\nmask\n```\n\n後の本文。\n"

    masked = pyfltr.text.exclude_fence.mask_fenced_blocks_under_headings(text, ["## 背景"])

    assert masked == text.replace("mask\n", "\n")


@pytest.mark.parametrize(
    "block",
    [
        "- ```bash\n  code\n  ```",
        "* ```bash\n  code\n  ```",
        "1. ```bash\n   code\n   ```",
        "- ~~~\n  code\n  ~~~",
        "- 甲\n  - ```bash\n    code\n    ```",
        "- - ```bash\n    code\n    ```",
        "- 甲\n\n  ```bash\n  code\n  ```",
        "- ```bash\n  code",
    ],
)
@pytest.mark.parametrize("heading", ["## 背景", "## 対象外", None])
def test_text_after_fence_in_list_is_kept(block: str, heading: str | None) -> None:
    text = f"{heading or '## 節'}\n\n{block}\n\n本文。\n"

    masked = pyfltr.text.fences.mask_fenced_blocks(text, headings=["## 背景"] if heading is not None else None)

    assert masked.endswith("\n\n本文。\n")
    assert ("code" in masked) is (heading == "## 対象外")
