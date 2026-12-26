import re

_H2_HEADING_RE = re.compile(r"^##\s+")
_FENCE_LINE_RE = re.compile(r"^(?P<item>\s*(?:(?:[-+*]|\d{1,9}[.)])\s+)+)?(?(item)| {0,3})(?P<marker>`{3,}(?!.*`)|~{3,})")


def mask_fenced_blocks(
    text: str,
    *,
    headings: list[str] | None = None,
    preserve_columns: bool = False,
) -> str:
    if not text or headings == []:
        return text
    heading_set = set(headings) if headings is not None else None
    in_target_section = headings is None
    in_fence = False
    fence_char = ""
    fence_len = 0
    item_indent = 0
    out: list[str] = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\n").rstrip("\r")
        tail = line[len(body) :]
        if in_fence and body.strip() and _indent_width(body) < item_indent:
            in_fence = False
        if not in_fence and heading_set is not None and _H2_HEADING_RE.match(body):
            in_target_section = body.strip() in heading_set
        if not in_fence:
            match = _FENCE_LINE_RE.match(body)
            if match is not None:
                marker = match["marker"]
                item_indent = len((match["item"] or "").expandtabs(4))
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            out.append(line)
            continue
        close = re.match(
            rf"^ {{{item_indent},{item_indent + 3}}}{re.escape(fence_char)}{{{fence_len},}}\s*$", body.expandtabs(4)
        )
        if close is not None:
            in_fence = False
            out.append(line)
        elif not in_target_section:
            out.append(line)
        elif preserve_columns:
            out.append(" " * len(body) + tail)
        else:
            out.append(tail if tail else " ")
    return "".join(out)


def _indent_width(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip())
