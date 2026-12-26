import bisect
import itertools
import pathlib
import re

import pyfltr.text.fences

_DICT_DIR = pathlib.Path(__file__).resolve().parent
DENY_PATH = _DICT_DIR / "words.txt"
ALLOW_PATH = _DICT_DIR / "words_allow.txt"


_KANJI_CLASS = r"[一-鿿]"
_KANJI_LEFT_BOUNDARY = rf"(?<!{_KANJI_CLASS})"
_SINGLE_KANJI_STEM_RE = re.compile(rf"\A{_KANJI_CLASS}\[")


def _with_kanji_left_boundary(pattern: str) -> str:
    if pattern.startswith(("(?<!", "(?!")):
        return pattern
    if _SINGLE_KANJI_STEM_RE.match(pattern) is None:
        return pattern
    return _KANJI_LEFT_BOUNDARY + pattern


def load_patterns(path: pathlib.Path, *, kanji_left_boundary: bool = False) -> list[tuple[re.Pattern[str], str | None]]:
    if not path.is_file():
        return []
    patterns: list[tuple[re.Pattern[str], str | None]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        head, sep, tail = stripped.partition("\t")
        replacement = tail if sep else None
        if kanji_left_boundary:
            head = _with_kanji_left_boundary(head)
        try:
            patterns.append((re.compile(head), replacement))
        except re.error:
            continue
    return patterns


def mask_allowed(text: str, allow_patterns: list[tuple[re.Pattern[str], str | None]]) -> str:
    masked = text
    for ap, _ in allow_patterns:
        masked = ap.sub(lambda m: " " * len(m.group(0)), masked)
    return masked


_BLOCKQUOTE_LINE_RE = re.compile(r"(?m)^>.*$")


def mask_blockquote_lines(text: str) -> str:
    return _BLOCKQUOTE_LINE_RE.sub(lambda m: " " * len(m.group(0)), text)


def mask_fenced_code_blocks(text: str) -> str:
    return pyfltr.text.fences.mask_fenced_blocks(text, preserve_columns=True)


_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]+)\1")


def mask_inline_code(text: str) -> str:
    return _INLINE_CODE_RE.sub(lambda m: m.group(1) + " " * len(m.group(2)) + m.group(1), text)


def _mask_syntax(text: str) -> str:
    return mask_inline_code(mask_fenced_code_blocks(mask_blockquote_lines(text)))


def scan_text(
    text: str,
    deny_patterns: list[tuple[re.Pattern[str], str | None]],
    allow_patterns: list[tuple[re.Pattern[str], str | None]],
) -> list[tuple[int, int, str, str, str | None]]:
    if not deny_patterns or text.isascii():
        return []
    syntax_masked = _mask_syntax(text)
    lines = text.split("\n")
    # ASCIIだけの行は中身を除く。前の行の改行から一致する語があるため、改行は残す。 pyfltr: allow-comment
    kept = ["" if line.isascii() else line for line in syntax_masked.split("\n")]
    starts = [0, *itertools.accumulate(len(line) + 1 for line in kept)]
    masked = mask_allowed("\n".join(kept), allow_patterns)
    hits: list[tuple[int, int, str, str, str | None]] = []
    for dp, replacement in deny_patterns:
        for m in dp.finditer(masked):
            first = bisect.bisect_right(starts, m.start()) - 1
            last = bisect.bisect_right(starts, m.end()) - 1
            col = m.start() - starts[first] + 1 if kept[first] else len(lines[first]) + 1
            snippet = "\n".join(lines[first : last + 1]).rstrip()
            hits.append((first + 1, col, m.group(0), snippet, replacement))
    if not hits:
        return []
    # 許可する語は、除いた行から続けて一致することがあるため、全文でも確かめる。 pyfltr: allow-comment
    allowed_lines = mask_allowed(syntax_masked, allow_patterns).split("\n")
    hits = [hit for hit in hits if "\n".join(allowed_lines[hit[0] - 1 :][:2]).startswith(hit[2], hit[1] - 1)]
    hits.sort(key=lambda h: (h[0], h[1]))
    return hits


def first_hit(
    text: str,
    deny_patterns: list[tuple[re.Pattern[str], str | None]],
    allow_patterns: list[tuple[re.Pattern[str], str | None]],
) -> bool:
    return bool(scan_text(text, deny_patterns, allow_patterns))
