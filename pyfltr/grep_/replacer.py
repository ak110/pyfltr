import bisect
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
    line_starts = pyfltr.grep_.scanner.line_start_offsets(before_content)

    matches = [
        found
        for found in _find_matches(before_content, search_pattern, whole_text=whole_text)
        if _in_line_ranges(found, line_starts, line_ranges)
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
    expected, after_bytes = _replace_matches(decoded, matches, replacement)
    try:
        actual = pyfltr.grep_.scanner.decode_bytes(after_bytes, decoded.file_encoding)
    except UnicodeDecodeError as exc:
        raise UnicodeEncodeError(decoded.encoding, replacement, 0, len(replacement), exc.reason) from exc
    if actual.bom != decoded.bom or actual.text != expected:
        index = next(
            (i for i, (a, b) in enumerate(zip(actual.text, expected, strict=False)) if a != b),
            min(len(actual.text), len(expected)),
        )
        raise UnicodeEncodeError(decoded.encoding, expected, index, index + 1, "lossy conversion")
    after_content = pyfltr.grep_.scanner.normalize_newlines(expected)
    records = _build_replace_records(
        file=file,
        matches=matches,
        replacement=replacement,
        before_content=before_content,
    )
    return ReplacementResult(before_content, after_content, decoded.original, after_bytes, len(matches), records)


def _build_byte_offsets(body: bytes, codec: str) -> tuple[list[int], list[bytes]]:
    decoder = codecs.getincrementaldecoder(codec)(errors="strict")
    byte_offsets = [0]
    shifts = [b""] if codec.startswith("iso2022_") or codec == "hz" else []
    state = decoder.getstate()[1]
    sequences = {state: b""}
    control_start = 0
    for index, byte in enumerate(body, start=1):
        decoded = decoder.decode(bytes((byte,)))
        if decoded:
            if codec == "utf-7" and len(decoded) > 1 and byte != ord("-"):
                byte_offsets.extend([index - 1] * (len(decoded) - 1))
                byte_offsets.append(index)
            else:
                byte_offsets.extend([index] * len(decoded))
            if shifts:
                shifts.extend([sequences[state]] * len(decoded))
                control_start = index
        elif shifts:
            pending, next_state = decoder.getstate()
            if not pending:
                if next_state not in sequences:
                    sequences[next_state] = sequences[state] + body[control_start:index]
                state = next_state
                control_start = index
    final = decoder.decode(b"", final=True)
    if final:
        byte_offsets.extend([len(body)] * len(final))
    return byte_offsets, shifts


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
    decoded: pyfltr.grep_.scanner.DecodedFile,
    matches: list[_Found],
    replacement: str,
) -> tuple[str, bytes]:
    byte_offsets, shifts = _build_byte_offsets(decoded.body, decoded.encoding)
    raw_offsets = _build_raw_offsets(decoded.text) if "\r" in decoded.text else range(len(decoded.text) + 1)
    content_parts: list[str] = []
    byte_parts: list[bytes] = []
    cursor = 0
    for found in matches:
        start, end = raw_offsets[found.start], raw_offsets[found.end]
        expanded = found.match.expand(replacement)
        content_parts.extend((decoded.text[cursor:start], expanded))
        byte_parts.append(_unchanged_bytes(decoded, byte_offsets, cursor, start))
        if shifts and shifts[start]:
            byte_parts.append({"hz": b"~}", "iso2022_kr": b"\x0f"}.get(decoded.encoding, b"\x1b(B"))
        byte_parts.append(expanded.encode(decoded.encoding))
        if shifts:
            byte_parts.append(shifts[end])
        cursor = end
    content_parts.append(decoded.text[cursor:])
    byte_parts.append(_unchanged_bytes(decoded, byte_offsets, cursor, len(decoded.text)))
    byte_parts.append(decoded.body[byte_offsets[-1] :])
    if decoded.encoding == "utf-7":
        _terminate_utf7_shifts(byte_parts)
    return "".join(content_parts), decoded.bom + b"".join(byte_parts)


def _unchanged_bytes(decoded: pyfltr.grep_.scanner.DecodedFile, offsets: list[int], start: int, end: int) -> bytes:
    inner_start, inner_end = start, end
    if start < len(decoded.text) and offsets[start] == offsets[start + 1]:
        inner_start = bisect.bisect_right(offsets, offsets[start]) - 1
    if end < len(decoded.text) and offsets[end] == offsets[end + 1]:
        inner_end = bisect.bisect_left(offsets, offsets[end]) - 1
    if (inner_start, inner_end) == (start, end):
        return decoded.body[offsets[start] : offsets[end]]
    if inner_start > inner_end:
        return decoded.text[start:end].encode(decoded.encoding)
    return (
        decoded.text[start:inner_start].encode(decoded.encoding)
        + decoded.body[offsets[inner_start] : offsets[inner_end]]
        + decoded.text[inner_end:end].encode(decoded.encoding)
    )


def _terminate_utf7_shifts(parts: list[bytes]) -> None:
    pending = False
    for i, part in enumerate(parts):
        if not part:
            continue
        if pending and re.match(rb"[A-Za-z0-9+/-]", part):
            parts[i] = b"-" + part
        pending = re.search(rb"\+[A-Za-z0-9+/]+\Z", part) is not None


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


def _in_line_ranges(found: _Found, line_starts: list[int], line_ranges: list[tuple[int, int]]) -> bool:
    first = pyfltr.grep_.scanner.find_line_index(line_starts, found.start)
    last = pyfltr.grep_.scanner.find_line_index(line_starts, max(found.start, found.end - 1))
    return any(start <= first and last < end for start, end in line_ranges)
