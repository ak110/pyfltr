import re

import pytest

from pyfltr.comment_check.check import candidates, extract


@pytest.mark.parametrize(
    ("suffix", "source", "expected"),
    [
        (
            ".py",
            '#!/usr/bin/env python\n# coding: utf-8\n# /// script\n# requires-python = ">=3.11"\n# ///\n'
            '"""runtime docs pyfltr: allow-comment"""\nx = "#"  # noqa\n# forbidden\n',
            "forbidden",
        ),
        (".pyi", 'def fn():\n    """forbidden"""\n', "forbidden"),
        (".py", 'class A:\n    x: int = 1\n    """forbidden"""\n', "forbidden"),
        (".py", 'def fn():\n    y = 1\n    """forbidden"""\n    return y\n', "forbidden"),
        (".py", 'import os\n"""forbidden"""\n', "forbidden"),
        (".py", 'x = "literal"\nprint("literal")\n', None),
        (".ts", "const a = /https?:\\/\\//; const b = `// literal`; // forbidden", "forbidden"),
        (".js", '// ==UserScript==\n// @name Project\n// ==/UserScript==\nlet a = "//"; /* forbidden */', "forbidden"),
        (".jsx", "const a = <div>{/* forbidden */}</div>;", "forbidden"),
        (".svelte", '<script>let a = "//"; // forbidden\n</script>', "forbidden"),
        (".html", '<div title="<!-- literal -->"><!-- forbidden --></div>', "forbidden"),
        (".css", 'a { content: "/* literal */"; } /* forbidden */', "forbidden"),
        (".rs", 'let s = r#"// literal"#; // SAFETY: invariant\n/* forbidden */', "forbidden"),
        (".cs", 'var s = @"// literal "" text"; // forbidden', "forbidden"),
        (".sh", 'echo "# literal" ${value#word}\ncat <<EOF\n# literal\nEOF\n# forbidden', "forbidden"),
        (".ps1", '$a = "# literal"\n<# forbidden #>', "forbidden"),
        (".tsx", "const a = <p>https://example.org{/* forbidden */}</p>;", "forbidden"),
        (".ts", "const a = `literal ${value /* forbidden */}`;", "forbidden"),
        (".svelte", "<p value={value /* forbidden */}>https://example.org</p>", "forbidden"),
        (".cs", 'var s = $"value: {"// literal"}"; // forbidden', "forbidden"),
        (".cs", 'var s = $$"""value: {{42 /* forbidden */}}""";', "forbidden"),
        (".sh", "echo \"$(printf 'a' # forbidden\n)\"", "forbidden"),
        (".js", "x++ / y /* forbidden */", "forbidden"),
        (".js", "function f() {} /[//]/.test(s); // forbidden", "forbidden"),
        (".bash", "cat <<\\EOF\n# literal\nEOF\n# forbidden", "forbidden"),
        (".svelte", "<p>{a < b /* forbidden */}</p>", "forbidden"),
        (".bash", "cat <<'EOF-1'\n# literal\nEOF-1\n# forbidden", "forbidden"),
        (".sh", 'cat <<-"EOF 2"\n\t# literal\n\tEOF 2\n# forbidden', "forbidden"),
        (".sh", "cat <<E'OF-'2\n# literal\nEOF-2\n# forbidden", "forbidden"),
        (".svelte", "<p>{a<b /* forbidden */}</p>", "forbidden"),
        (".svelte", "<input /><script>const s = '// literal';</script><p>{a<b /* forbidden */}</p>", "forbidden"),
        (".js", "try {} finally {} /[//]/.test(s); // forbidden", "forbidden"),
        (".js", "const f = function () {} / y /* forbidden */", "forbidden"),
        (".js", "function f() /* forbidden */ {} /[//]/.test(s);", "forbidden"),
        (".toml", "# excluded", None),
    ],
)
def test_candidates(suffix: str, source: str, expected: str | None) -> None:
    assert [comment.normalized for comment in candidates(source, suffix, [])] == ([] if expected is None else [expected])


@pytest.mark.parametrize(
    ("suffix", "source", "expected"),
    [
        (".sh", "x=$((1<<2))\n# a\n", ["a"]),
        (".sh", "(( y = 1 << 3 ))\n# a\n", ["a"]),
        (".sh", 'x="$(( (1<<2) + 1 ))"\n# a\n', ["a"]),
        (".sh", "((cat <<EOF) )\n# literal\nEOF\n# a\n", ["a"]),
        (".sh", "y=$((cat <<EOF) | (cat))\n# literal\nEOF\n# a\n", ["a"]),
        (".sh", "x=$'it\\'s'\n# a\necho 'b'\n# c\n", ["a", "c"]),
        (".sh", "x=$$'a\\'\n# a\n", ["a"]),
        (".sh", "x=\\$'a\\'\n# a\n", ["a"]),
        (".tsx", "const f = <T extends unknown>(x: T) => x;\n// a\n// b\n", ["a", "b"]),
        (".tsx", "const f = <T extends Map<string, number>, U>(x: T) => x;\n// a\n", ["a"]),
        (".tsx", "const f = <const T,>(x: T) => x;\n// a\n", ["a"]),
        (".tsx", "const f = <T = unknown,>(x: T) => x;\n// a\n", ["a"]),
        (".tsx", 'const a = <Foo extends="b">// text</Foo>;\n// a\n', ["a"]),
        (".tsx", "const a = <Foo extends>// text</Foo>;\n// a\n", ["a"]),
        (".ts", "const a = x! / 2; // a\nlet y = z / 3; // b\n", ["a", "b"]),
        (".ts", "const a = x[0]! / 2; // a\nlet y = f()! / 3; // b\n", ["a", "b"]),
        (".ts", "if (!/[//]/.test(s)) return !/[//]/.test(t); // a\n", ["a"]),
        (".ts", "if (a) b(); else !/[//]/.test(s); // a\n", ["a"]),
        (".ts", "a\n!/[//]/.test(s); // a\n", ["a"]),
        (".ts", "const a = b !== /[//]/; // a\n", ["a"]),
        (".ts", "for (const m of /[/*]/.exec(s)) {} // a\n// b\n", ["a", "b"]),
        (".ts", "const a = Foo.of / 2; // a\nlet y = z / 3; // b\n", ["a", "b"]),
        (".tsx", "const f = <T extends[number]>(x: T) => x;\n// a\n", ["a"]),
        (".tsx", "const a = <p><Select<(x: A) => B> value='a'>// text</Select></p>;\n// a\n", ["a"]),
    ],
)
def test_comments_after_ambiguous_syntax(suffix: str, source: str, expected: list[str]) -> None:
    assert [comment.normalized for comment in candidates(source, suffix, [])] == expected


@pytest.mark.parametrize(
    "directive",
    [
        "noqa: F401",
        "type: ignore[assignment]",
        "pyright: ignore",
        "pylint: disable=unused-import",
        "mypy: disable-error-code=assignment",
        "ruff: noqa",
        "fmt: off",
        "isort: skip",
        "isort: skip_file",
        "isort: split",
        "ruff: isort: skip_file",
        "pyright: strict",
        "pyright: basic",
        "pyright: reportMissingImports=false",
        'mypy: disallow-untyped-defs, disable-error-code="misc, union-attr"',
        "pragma: no cover",
        "shellcheck disable=SC2086",
        "shellcheck source=/dev/null",
        "shellcheck shell=bash",
        "nosemgrep: python.lang.security",
        "gitleaks:allow",
        "editorconfig-checker-disable-line",
        "test-copy-contract: 旧版との互換性のため固定する",
        "SPDX-License-Identifier: MIT",
        "Copyright 2026",
    ],
)
def test_directives(directive: str) -> None:
    assert not list(candidates(f"# {directive}\n", ".py", []))


@pytest.mark.parametrize(
    ("suffix", "source"),
    [
        (".ts", '/// <reference types="vite/client" />\n'),
        (".tsx", "/** @jsxImportSource preact */\n"),
        (".ts", "// @vitest-environment jsdom\n"),
        (".svelte", "<!-- svelte-ignore a11y_click_events_have_key_events -->\n<div></div>\n"),
        (".ps1", "#Requires -Version 7\n"),
    ],
)
def test_language_directives(suffix: str, source: str) -> None:
    assert not list(candidates(source, suffix, []))


@pytest.mark.parametrize("body", ["pyright: strictly speaking", "mypy: explain the workaround here"])
def test_directive_like_prose(body: str) -> None:
    assert [comment.normalized for comment in candidates(f"# {body}\n", ".py", [])] == [body]


def test_explicit_exceptions() -> None:
    source = (
        "# Navigation: update the schema and the migration together pyfltr: allow-comment\n"
        "# External   constraint: required by the runtime\n"
        "# Unapproved comment\n"
    )
    result = list(candidates(source, ".py", [re.compile(r"^External constraint:")]))
    assert [comment.normalized for comment in result] == ["Unapproved comment"]


def test_python_strings_in_every_statement_body_are_found() -> None:
    source = (
        "class A:\n    'a'\n    async def f(self, x=lambda: 'no'):\n        'b'\n        match x:\n            case 1:\n"
        "                'c'\n        try:\n            'd'\n        except* ValueError:\n            'e'\n        else:\n"
        "            'f'\n        finally:\n            'g'\n"
    )
    bodies = [comment.body for comment in extract(source, ".py") if comment.docstring]
    assert bodies == ["a", "b", "c", "d", "e", "f", "g"]


def test_long_elif_chain_is_extracted() -> None:
    source = "if x == 0:\n    pass\n" + "".join(f"elif x == {i}:\n    pass\n" for i in range(1, 1200))
    source += "else:\n    'last'  # note\n"
    assert [(comment.line, comment.body) for comment in extract(source, ".py")] == [(2402, "last"), (2402, "note")]
