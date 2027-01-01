import markdown_it
import markdown_it.token
import markdown_it.utils
import pytest

from pyfltr.markdown_structure import check


def test_masks_each_paragraph_once(mocker) -> None:
    paragraphs = ["外（内（注））と`（無視。記号）`。次。\n", "**強調。**続き。\n", "[リンク。](doc.md)本文。\n"]
    source = "\n".join(paragraphs)
    mask = mocker.spy(check, "_mask")
    issues, insertions = check.inspect(source)
    assert [call.args[0] for call in mask.call_args_list] == paragraphs
    breaks = [source.index(word) for word in ("次", "続き", "本文")]
    assert [issue.offset for issue in issues] == [source.index("（注"), *(end - 1 for end in breaks)]
    assert insertions == dict.fromkeys(breaks, "")


def test_independent_blocks_do_not_require_full_parse_per_break(monkeypatch: pytest.MonkeyPatch) -> None:
    source = ("甲。乙。\n\n- 丙。丁。\n\n") * 200
    parsed_lengths: list[int] = []
    original_parse = markdown_it.MarkdownIt.parse

    def count_parse(
        parser: markdown_it.MarkdownIt, text: str, env: markdown_it.utils.EnvType | None = None
    ) -> list[markdown_it.token.Token]:
        parsed_lengths.append(len(text))
        return original_parse(parser, text, env)

    monkeypatch.setattr(markdown_it.MarkdownIt, "parse", count_parse)
    issues, insertions = check.inspect(source)
    assert len(issues) == len(insertions) == 400
    assert sum(parsed_lengths) < 6 * len(source)


@pytest.mark.parametrize("unclosed", ["閉じ忘れ（注", "# 見出し（注", "| 列（注 |\n| --- |\n| 値 |", "- 項目（注"])
def test_unclosed_parenthesis_does_not_affect_following_blocks(unclosed: str) -> None:
    issues, _ = check.inspect(f"{unclosed}\n\n通常の文（注）\n")
    assert not issues


def test_nested_parenthesis_is_reported_within_block() -> None:
    issues, _ = check.inspect("外側（内側（注））\n")
    assert [issue.offset for issue in issues] == [5]


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("1. 1\n   甲。乙。\n", "1. 1\n   甲。\n   乙。\n"),
        ("1. 1。乙。\n   丙。\n", "1. 1。\n   乙。\n   丙。\n"),
        ("- 甲。乙。\n", "- 甲。\n  乙。\n"),
    ],
)
def test_break_in_list_keeps_continuation_indent(source: str, expected: str) -> None:
    _, insertions = check.inspect(source, fix=True)
    fixed = source
    for position, indent in sorted(insertions.items(), reverse=True):
        fixed = f"{fixed[:position]}\n{indent}{fixed[position:]}"
    assert fixed == expected


def test_unclosed_parenthesis_does_not_affect_other_table_cells() -> None:
    head = "| 甲 | 乙 |\n| --- | --- |\n"
    assert not check.inspect(head + "| 値（注 | 次（注） |\n| 値（注） | 次（注） |\n")[0]
    issues, _ = check.inspect(head + "| 値 | 外（甲 \\| 内（注）） |\n")
    assert len(issues) == 1
