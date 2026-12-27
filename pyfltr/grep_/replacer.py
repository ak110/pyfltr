import codecs
import collections.abc
import dataclasses
import hashlib
import pathlib
import re

import pyfltr.grep_.scanner
from pyfltr.grep_.types import ReplaceRecord


@dataclasses.dataclass(frozen=True)
class ReplacementResult:
    before_content: str
    after_content: str
    before_bytes: bytes
    after_bytes: bytes
    count: int
    records: list[ReplaceRecord]


@dataclasses.dataclass(frozen=True)
class _Found:
    start: int
    end: int
    match: re.Match[str]


def apply_replace_to_file(
    file: pathlib.Path,
    pattern: re.Pattern[str],
    replacement: str,
    *,
    encoding: str,
    whole_text: bool = False,
) -> ReplacementResult:
    decoded = pyfltr.grep_.scanner.read_decoded_file(file, encoding)
    before_content = pyfltr.grep_.scanner.normalize_newlines(decoded.text)
    matches = list(_find_matches(before_content, pattern, whole_text=whole_text))
    return _finalize_replace(file, decoded, before_content, matches, replacement)


def apply_block_replace_to_file(
    file: pathlib.Path,
    search_pattern: re.Pattern[str],
    replacement: str,
    anchor: re.Pattern[str],
    *,
    before_context: int,
    after_context: int,
    encoding: str,
    whole_text: bool = False,
) -> ReplacementResult:
    decoded = pyfltr.grep_.scanner.read_decoded_file(file, encoding)
    before_content = pyfltr.grep_.scanner.normalize_newlines(decoded.text)
    line_ranges = pyfltr.grep_.scanner.compute_block_ranges(
        before_content,
        anchor,
        before_context=before_context,
        after_context=after_context,
    )
    char_ranges = _line_ranges_to_char_ranges(before_content, line_ranges)

    matches = [
        found
        for found in _find_matches(before_content, search_pattern, whole_text=whole_text)
        if _offset_in_ranges(found.start, found.end, char_ranges)
    ]
    return _finalize_replace(file, decoded, before_content, matches, replacement)


def _finalize_replace(
    file: pathlib.Path,
    decoded: pyfltr.grep_.scanner.DecodedFile,
    before_content: str,
    matches: list[_Found],
    replacement: str,
) -> ReplacementResult:
    if not matches:
        return ReplacementResult(before_content, before_content, decoded.original, decoded.original, 0, [])
    byte_offsets = _build_byte_offsets(decoded.body, decoded.encoding)
    raw_offsets = _build_raw_offsets(decoded.text) if "\r" in decoded.text else None
    after_content, after_bytes, count = _replace_matches(
        before_content, decoded, byte_offsets, raw_offsets, matches, replacement
    )
    records = _build_replace_records(
        file=file,
        matches=matches,
        replacement=replacement,
        before_content=before_content,
    )
    return ReplacementResult(before_content, after_content, decoded.original, decoded.bom + after_bytes, count, records)


def _build_byte_offsets(body: bytes, codec: str) -> list[int]:
    decoder = codecs.getincrementaldecoder(codec)(errors="strict")
    byte_offsets = [0]
    for index, byte in enumerate(body, start=1):
        decoded = decoder.decode(bytes((byte,)))
        if decoded:
            byte_offsets.extend([index] * len(decoded))
    final = decoder.decode(b"", final=True)
    if final:
        byte_offsets.extend([len(body)] * len(final))
    return byte_offsets


def _build_raw_offsets(content: str) -> list[int]:
    raw_offsets = [0]
    index = 0
    length = len(content)
    while index < length:
        index += 2 if content[index : index + 2] == "\r\n" else 1
        raw_offsets.append(index)
    return raw_offsets


def _find_matches(content: str, pattern: re.Pattern[str], *, whole_text: bool) -> collections.abc.Iterator[_Found]:
    if whole_text:
        for match in pattern.finditer(content):
            yield _Found(match.start(), match.end(), match)
        return
    for offset, line in zip(pyfltr.grep_.scanner.line_start_offsets(content), content.splitlines(), strict=False):
        for match in pattern.finditer(line):
            yield _Found(offset + match.start(), offset + match.end(), match)


def _replace_matches(
    content: str,
    decoded: pyfltr.grep_.scanner.DecodedFile,
    byte_offsets: list[int],
    raw_offsets: list[int] | None,
    matches: list[_Found],
    replacement: str,
) -> tuple[str, bytes, int]:
    content_parts: list[str] = []
    byte_parts: list[bytes] = []
    cursor = 0
    count = 0
    for found in matches:
        expanded = found.match.expand(replacement)
        content_parts.extend((content[cursor : found.start], expanded))
        start_raw = cursor if raw_offsets is None else raw_offsets[cursor]
        end_raw = found.start if raw_offsets is None else raw_offsets[found.start]
        byte_parts.extend(
            (
                decoded.body[byte_offsets[start_raw] : byte_offsets[end_raw]],
                expanded.encode(decoded.encoding),
            )
        )
        cursor = found.end
        count += 1
    content_parts.append(content[cursor:])
    tail_raw = cursor if raw_offsets is None else raw_offsets[cursor]
    byte_parts.append(decoded.body[byte_offsets[tail_raw] :])
    return "".join(content_parts), b"".join(byte_parts), count


def compute_hash(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def _build_replace_records(
    *,
    file: pathlib.Path,
    matches: list[_Found],
    replacement: str,
    before_content: str,
) -> list[ReplaceRecord]:
    line_starts = pyfltr.grep_.scanner.line_start_offsets(before_content)
    lines_before = before_content.splitlines()
    records: list[ReplaceRecord] = []
    for found in matches:
        start_pos = found.start
        end_pos = found.end
        line_index = pyfltr.grep_.scanner.find_line_index(line_starts, start_pos)
        line_no = line_index + 1
        col = start_pos - line_starts[line_index] + 1
        before_line = lines_before[line_index] if line_index < len(lines_before) else ""
        before_text = found.match.group(0)
        after_text = found.match.expand(replacement)
        end_line_index = pyfltr.grep_.scanner.find_line_index(line_starts, max(end_pos - 1, start_pos))
        if end_line_index == line_index:
            within_start = col - 1
            within_end = end_pos - line_starts[line_index]
            after_line = before_line[:within_start] + after_text + before_line[within_end:]
        else:
            within_start = col - 1
            after_line = before_line[:within_start] + after_text
        records.append(
            ReplaceRecord(
                file=file,
                line=line_no,
                col=col,
                before_line=before_line,
                after_line=after_line,
                before_text=before_text,
                after_text=after_text,
            )
        )
    return records


def _line_ranges_to_char_ranges(text: str, line_ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    line_starts = pyfltr.grep_.scanner.line_start_offsets(text)
    result: list[tuple[int, int]] = []
    for start_line, end_line in line_ranges:
        char_start = line_starts[start_line] if start_line < len(line_starts) else len(text)
        char_end = line_starts[end_line] if end_line < len(line_starts) else len(text)
        result.append((char_start, char_end))
    return result


def _offset_in_ranges(start: int, end: int, char_ranges: list[tuple[int, int]]) -> bool:
    return any(range_start <= start and end <= range_end for range_start, range_end in char_ranges)
