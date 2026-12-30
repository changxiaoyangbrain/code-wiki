#!/usr/bin/env python3
"""Zero-dependency multi-language symbol span engine for Code Wiki validation.

Supports Python (.py via stdlib `ast`) plus brace-delimited languages via
line-preserving lexical sanitizers and balanced declaration scanners:
- TypeScript / JavaScript / TSX / JSX (.ts, .tsx, .js, .jsx, .mjs, .cjs)
- Go (.go)
- Rust (.rs)
- Java (.java)
"""

from __future__ import annotations

import ast
import re
from bisect import bisect_left
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_SYMBOL_EXTENSIONS: frozenset[str] = frozenset(
    {".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java"}
)

_TS_JS_EXTENSIONS: frozenset[str] = frozenset(
    {".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"}
)

UPPER_CONST_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
PASCAL_IDENT_RE = re.compile(r"^[A-Z][A-Za-z0-9_]*$")
JS_IDENT_RE = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*")
STD_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

_JS_REGEX_PRECEDING_PUNCT = frozenset(
    {"(", "[", "{", "}", ";", ",", ":", "=", "?", "!", "~", "&", "|", "^", "+", "-", "*", "%"}
)
_JS_REGEX_PRECEDING_KEYWORDS = frozenset(
    {
        "return",
        "throw",
        "case",
        "delete",
        "void",
        "typeof",
        "yield",
        "await",
        "in",
        "of",
        "instanceof",
        "new",
        "else",
        "do",
    }
)
_TS_TYPE_PREFIX_KEYWORDS = frozenset(
    {
        "readonly",
        "keyof",
        "typeof",
        "infer",
        "unique",
        "asserts",
        "is",
        "extends",
        "new",
        "abstract",
    }
)
_TS_TOP_MODIFIERS = frozenset({"export", "default", "declare", "abstract", "async"})
_TS_CLASS_MODIFIERS = frozenset(
    {
        "public",
        "private",
        "protected",
        "static",
        "readonly",
        "abstract",
        "override",
        "declare",
        "accessor",
        "async",
    }
)
_JAVA_MODIFIERS = frozenset(
    {
        "public",
        "protected",
        "private",
        "static",
        "final",
        "abstract",
        "synchronized",
        "native",
        "strictfp",
        "default",
        "sealed",
        "transient",
        "volatile",
    }
)
_JAVA_CONTROL_KEYWORDS = frozenset(
    {"if", "for", "while", "switch", "catch", "synchronized", "try", "return", "throw", "new"}
)


@dataclass(frozen=True)
class SymbolIndex:
    symbols: dict[str, list[tuple[int, int]]]
    parse_error: str | None = None


def supports_symbol_indexing(file_path: Path) -> bool:
    """Return True if `file_path` has one of the 10 supported source extensions."""
    return file_path.suffix.lower() in SUPPORTED_SYMBOL_EXTENSIONS


class _LineTable:
    """Fast 1-based line lookup preserving exact newline positions."""

    def __init__(self, text: str) -> None:
        self._newlines = [idx for idx, ch in enumerate(text) if ch == "\n"]

    def line_at(self, offset: int) -> int:
        return bisect_left(self._newlines, max(0, offset)) + 1


def _record_symbol(
    symbols: dict[str, list[tuple[int, int]]], name: str, span: tuple[int, int]
) -> None:
    if not name:
        return
    start, end = span
    norm = (start, max(start, end))
    bucket = symbols.setdefault(name, [])
    if norm not in bucket:
        bucket.append(norm)


def _blank_range(out: list[str], start: int, end: int) -> None:
    for idx in range(start, end):
        if out[idx] != "\n":
            out[idx] = " "


def _blank_as_quoted_placeholder(out: list[str], start: int, end: int) -> None:
    """Replace `[start, end)` with `"   "` while preserving every `\n`."""
    _blank_range(out, start, end)
    if start < end and out[start] != "\n":
        out[start] = '"'
    if end - 1 > start and out[end - 1] != "\n":
        out[end - 1] = '"'


# ---------------------------------------------------------------------------
# Python stdlib `ast` indexer
# ---------------------------------------------------------------------------


def _iter_assign_target_names(target: ast.expr) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, (ast.Tuple, ast.List)):
        names: list[str] = []
        for elt in target.elts:
            names.extend(_iter_assign_target_names(elt))
        return names
    return []


def _node_span(node: ast.AST) -> tuple[int, int]:
    start = getattr(node, "lineno", 1)
    decorators = getattr(node, "decorator_list", None) or []
    for dec in decorators:
        dec_line = getattr(dec, "lineno", start)
        if dec_line < start:
            start = dec_line
    end = getattr(node, "end_lineno", None) or start
    return (start, max(start, end))


def _index_python_source(source: str, filename: str) -> SymbolIndex:
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        err_line = f"line {exc.lineno}: " if exc.lineno else ""
        return SymbolIndex(
            symbols={},
            parse_error=f"Python AST parse failed ({err_line}{exc.msg})",
        )
    except ValueError as exc:
        return SymbolIndex(
            symbols={},
            parse_error=f"Python AST parse failed ({exc})",
        )

    symbols: dict[str, list[tuple[int, int]]] = {}

    def _visit_block(stmts: Sequence[ast.stmt], class_prefix: str | None) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                span = _node_span(stmt)
                _record_symbol(symbols, stmt.name, span)
                if class_prefix:
                    _record_symbol(symbols, f"{class_prefix}.{stmt.name}", span)
                _visit_block(stmt.body, None)
            elif isinstance(stmt, ast.ClassDef):
                span = _node_span(stmt)
                _record_symbol(symbols, stmt.name, span)
                qual = f"{class_prefix}.{stmt.name}" if class_prefix else stmt.name
                if class_prefix:
                    _record_symbol(symbols, qual, span)
                _visit_block(stmt.body, qual)
            elif class_prefix is None and isinstance(stmt, ast.Assign):
                span = _node_span(stmt)
                for tgt in stmt.targets:
                    for name in _iter_assign_target_names(tgt):
                        if UPPER_CONST_RE.match(name):
                            _record_symbol(symbols, name, span)
            elif class_prefix is None and isinstance(stmt, ast.AnnAssign):
                span = _node_span(stmt)
                for name in _iter_assign_target_names(stmt.target):
                    if UPPER_CONST_RE.match(name):
                        _record_symbol(symbols, name, span)
            elif isinstance(stmt, ast.If):
                _visit_block(stmt.body, class_prefix)
                _visit_block(stmt.orelse, class_prefix)
            elif isinstance(stmt, ast.Try):
                _visit_block(stmt.body, class_prefix)
                for handler in stmt.handlers:
                    _visit_block(handler.body, class_prefix)
                _visit_block(stmt.orelse, class_prefix)
                _visit_block(stmt.finalbody, class_prefix)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                _visit_block(stmt.body, class_prefix)

    _visit_block(tree.body, None)
    return SymbolIndex(symbols=symbols, parse_error=None)


# ---------------------------------------------------------------------------
# Line-preserving lexical sanitizers (comments, strings, templates, regexes)
# ---------------------------------------------------------------------------


def _scan_escaped_quote(source: str, start: int, quote: str) -> int:
    """Scan multi-line quoted literal (e.g. Rust `"..."`) from `start` to matching unescaped `quote`."""
    n = len(source)
    idx = start + 1
    while idx < n:
        ch = source[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == quote:
            return idx + 1
        idx += 1
    return n


def _try_scan_single_line_quote(
    source: str, start: int, quote: str, *, allow_escaped_newline: bool
) -> int | None:
    """Scan single-line `'...'` or `"..."`; return end index or None if unclosed before EOL."""
    n = len(source)
    idx = start + 1
    while idx < n:
        ch = source[idx]
        if ch == "\\":
            if idx + 1 >= n:
                return None
            nxt = source[idx + 1]
            if nxt in ("\n", "\r"):
                if not allow_escaped_newline:
                    return None
                if nxt == "\r" and idx + 2 < n and source[idx + 2] == "\n":
                    idx += 3
                else:
                    idx += 2
                continue
            idx += 2
            continue
        if ch in ("\n", "\r"):
            return None
        if ch == quote:
            return idx + 1
        idx += 1
    return None


_JSX_APOSTROPHE_SUFFIX_RE = re.compile(
    r"'(?:s|t|d|m|ll|re|ve)\b(?!')", re.IGNORECASE
)


def _can_start_js_quote(
    source: str, pos: int, quote: str, prev_token: str | None
) -> bool:
    """Reject JSX prose contractions/possessives (`don't`, `{user}'s`, `<b>Bob</b>'s`)."""
    if quote == "'" and pos > 0:
        prev_ch = source[pos - 1]
        if prev_ch.isalnum() or prev_ch in ("_", "$"):
            return prev_token in _JS_REGEX_PRECEDING_KEYWORDS
        if prev_ch in ("}", ")", "]") or (
            prev_ch == ">" and source[max(0, pos - 2) : pos] != "=>"
        ):
            if _JSX_APOSTROPHE_SUFFIX_RE.match(source, pos):
                return False
    return True


def _can_precede_js_regex(prev_token: str | None, next_ch: str) -> bool:
    if prev_token == "<":
        return False
    if next_ch == ">" and prev_token not in {"=", "(", "[", ",", ":", "?", "!", "return"}:
        return False
    if prev_token is None or prev_token == "=>":
        return True
    if prev_token in _JS_REGEX_PRECEDING_PUNCT:
        return True
    if prev_token in _JS_REGEX_PRECEDING_KEYWORDS:
        return True
    return False


def _try_scan_js_regex(source: str, slash_pos: int) -> int | None:
    """If `source[slash_pos]` begins a valid single-line JS regex literal, return end index (incl. flags)."""
    n = len(source)
    idx = slash_pos + 1
    if idx >= n or source[idx] in ("\n", "\r", "*", "/"):
        return None
    in_charset = False
    while idx < n:
        ch = source[idx]
        if ch in ("\n", "\r"):
            return None
        if ch == "\\":
            if idx + 1 >= n or source[idx + 1] in ("\n", "\r"):
                return None
            idx += 2
            continue
        if ch == "[" and not in_charset:
            in_charset = True
            idx += 1
            continue
        if ch == "]" and in_charset:
            in_charset = False
            idx += 1
            continue
        if ch == "/" and not in_charset:
            end = idx + 1
            while end < n and source[end].isalpha():
                end += 1
            return end
        idx += 1
    return None


def _scan_js_template(source: str, tick_pos: int) -> int:
    """Scan a JS/TS template literal `` `...${...}...` `` and return index past closing `` ` ``."""
    n = len(source)
    idx = tick_pos + 1
    while idx < n:
        ch = source[idx]
        if ch == "\\":
            idx += 2
            continue
        if ch == "`":
            return idx + 1
        if ch == "$" and idx + 1 < n and source[idx + 1] == "{":
            idx = _scan_js_template_expr(source, idx + 2)
            continue
        idx += 1
    return n


def _scan_js_template_expr(source: str, start: int) -> int:
    """Scan inside `${ ... }` until matching `}`, returning index past `}`."""
    n = len(source)
    idx = start
    brace_depth = 1
    prev_token: str | None = "{"
    while idx < n and brace_depth > 0:
        ch = source[idx]
        if ch.isspace():
            idx += 1
            continue
        two = source[idx : idx + 2]
        if two == "//":
            nl = source.find("\n", idx + 2)
            idx = n if nl == -1 else nl + 1
            continue
        if two == "/*":
            end_c = source.find("*/", idx + 2)
            idx = n if end_c == -1 else end_c + 2
            continue
        if ch in ('"', "'"):
            if _can_start_js_quote(source, idx, ch, prev_token):
                q_end = _try_scan_single_line_quote(
                    source, idx, ch, allow_escaped_newline=True
                )
                if q_end is not None:
                    idx = q_end
                    prev_token = '"'
                    continue
            prev_token = ch
            idx += 1
            continue
        if ch == "`":
            idx = _scan_js_template(source, idx)
            prev_token = '"'
            continue
        if ch == "/":
            next_ch = source[idx + 1] if idx + 1 < n else ""
            if _can_precede_js_regex(prev_token, next_ch):
                reg_end = _try_scan_js_regex(source, idx)
                if reg_end is not None:
                    idx = reg_end
                    prev_token = '"'
                    continue
            prev_token = "/"
            idx += 1
            continue
        if ch == "{":
            brace_depth += 1
            prev_token = "{"
            idx += 1
            continue
        if ch == "}":
            brace_depth -= 1
            prev_token = "}"
            idx += 1
            continue
        m_ident = JS_IDENT_RE.match(source, idx)
        if m_ident:
            prev_token = m_ident.group(0)
            idx = m_ident.end()
            continue
        if ch.isdigit():
            prev_token = "0"
            idx += 1
            while idx < n and (source[idx].isalnum() or source[idx] in "._"):
                idx += 1
            continue
        if two in ("=>", "++", "--"):
            prev_token = two
            idx += 2
            continue
        prev_token = ch
        idx += 1
    return idx


def _sanitize_js_ts(source: str) -> str:
    out = list(source)
    n = len(source)
    idx = 0
    prev_token: str | None = None
    while idx < n:
        ch = source[idx]
        if ch.isspace():
            idx += 1
            continue
        two = source[idx : idx + 2]
        if two == "//":
            nl = source.find("\n", idx + 2)
            end = n if nl == -1 else nl
            _blank_range(out, idx, end)
            idx = end
            continue
        if two == "/*":
            end_c = source.find("*/", idx + 2)
            end = n if end_c == -1 else end_c + 2
            _blank_range(out, idx, end)
            idx = end
            continue
        if ch in ('"', "'"):
            if _can_start_js_quote(source, idx, ch, prev_token):
                q_end = _try_scan_single_line_quote(
                    source, idx, ch, allow_escaped_newline=True
                )
                if q_end is not None:
                    _blank_as_quoted_placeholder(out, idx, q_end)
                    prev_token = '"'
                    idx = q_end
                    continue
            prev_token = ch
            idx += 1
            continue
        if ch == "`":
            end = _scan_js_template(source, idx)
            _blank_as_quoted_placeholder(out, idx, end)
            prev_token = '"'
            idx = end
            continue
        if ch == "/":
            next_ch = source[idx + 1] if idx + 1 < n else ""
            if _can_precede_js_regex(prev_token, next_ch):
                reg_end = _try_scan_js_regex(source, idx)
                if reg_end is not None:
                    _blank_as_quoted_placeholder(out, idx, reg_end)
                    prev_token = '"'
                    idx = reg_end
                    continue
            prev_token = "/"
            idx += 1
            continue
        m_ident = JS_IDENT_RE.match(source, idx)
        if m_ident:
            prev_token = m_ident.group(0)
            idx = m_ident.end()
            continue
        if ch.isdigit():
            prev_token = "0"
            idx += 1
            while idx < n and (source[idx].isalnum() or source[idx] in "._"):
                idx += 1
            continue
        if two in ("=>", "++", "--"):
            prev_token = two
            idx += 2
            continue
        prev_token = ch
        idx += 1
    return "".join(out)


def _sanitize_go(source: str) -> str:
    out = list(source)
    n = len(source)
    idx = 0
    while idx < n:
        two = source[idx : idx + 2]
        if two == "//":
            nl = source.find("\n", idx + 2)
            end = n if nl == -1 else nl
            _blank_range(out, idx, end)
            idx = end
            continue
        if two == "/*":
            end_c = source.find("*/", idx + 2)
            end = n if end_c == -1 else end_c + 2
            _blank_range(out, idx, end)
            idx = end
            continue
        ch = source[idx]
        if ch in ('"', "'"):
            q_end = _try_scan_single_line_quote(
                source, idx, ch, allow_escaped_newline=False
            )
            if q_end is not None:
                _blank_as_quoted_placeholder(out, idx, q_end)
                idx = q_end
                continue
            idx += 1
            continue
        if ch == "`":
            close = source.find("`", idx + 1)
            end = n if close == -1 else close + 1
            _blank_as_quoted_placeholder(out, idx, end)
            idx = end
            continue
        idx += 1
    return "".join(out)


def _try_scan_rust_raw_string(source: str, pos: int) -> int | None:
    """If `pos` begins a Rust raw string (`r"..."`, `r#"..."#`, `br#"..."#`, `cr#"..."#`), return end."""
    n = len(source)
    if pos > 0 and (source[pos - 1].isalnum() or source[pos - 1] == "_"):
        return None
    idx = pos
    if source[idx : idx + 2] in ("br", "cr"):
        idx += 2
    elif source[idx] == "r":
        idx += 1
    else:
        return None
    hashes = 0
    while idx < n and source[idx] == "#":
        hashes += 1
        idx += 1
    if idx >= n or source[idx] != '"':
        return None
    idx += 1
    closing = '"' + ("#" * hashes)
    close_pos = source.find(closing, idx)
    return n if close_pos == -1 else close_pos + len(closing)


def _try_scan_rust_char_literal(source: str, quote_pos: int) -> int | None:
    """Distinguish Rust char literals (`'{'`, `'\\''`, `'\\u{7B}'`) from lifetimes (`'a`, `'static`)."""
    n = len(source)
    if quote_pos + 2 >= n:
        return None
    nxt = source[quote_pos + 1]
    if nxt == "\\":
        if source[quote_pos + 2] == "\n":
            return None
        idx = quote_pos + 3
        while idx < n and source[idx] != "\n":
            if source[idx] == "'":
                return idx + 1
            idx += 1
        return None
    if nxt not in ("'", "\n") and source[quote_pos + 2] == "'":
        return quote_pos + 3
    return None


def _sanitize_rust(source: str) -> str:
    out = list(source)
    n = len(source)
    idx = 0
    while idx < n:
        two = source[idx : idx + 2]
        if two == "//":
            nl = source.find("\n", idx + 2)
            end = n if nl == -1 else nl
            _blank_range(out, idx, end)
            idx = end
            continue
        if two == "/*":
            start = idx
            depth = 1
            idx += 2
            while idx < n and depth > 0:
                pair = source[idx : idx + 2]
                if pair == "/*":
                    depth += 1
                    idx += 2
                elif pair == "*/":
                    depth -= 1
                    idx += 2
                else:
                    idx += 1
            _blank_range(out, start, idx)
            continue
        raw_end = _try_scan_rust_raw_string(source, idx)
        if raw_end is not None:
            _blank_as_quoted_placeholder(out, idx, raw_end)
            idx = raw_end
            continue
        if source[idx] in ("b", "c") and idx + 1 < n and source[idx + 1] == '"':
            if idx == 0 or not (source[idx - 1].isalnum() or source[idx - 1] == "_"):
                end = _scan_escaped_quote(source, idx + 1, '"')
                _blank_as_quoted_placeholder(out, idx, end)
                idx = end
                continue
        if source[idx] == "b" and idx + 1 < n and source[idx + 1] == "'":
            if idx == 0 or not (source[idx - 1].isalnum() or source[idx - 1] == "_"):
                ch_end = _try_scan_rust_char_literal(source, idx + 1)
                if ch_end is not None:
                    _blank_as_quoted_placeholder(out, idx, ch_end)
                    idx = ch_end
                    continue
        ch = source[idx]
        if ch == '"':
            end = _scan_escaped_quote(source, idx, '"')
            _blank_as_quoted_placeholder(out, idx, end)
            idx = end
            continue
        if ch == "'":
            ch_end = _try_scan_rust_char_literal(source, idx)
            if ch_end is not None:
                _blank_as_quoted_placeholder(out, idx, ch_end)
                idx = ch_end
                continue
        idx += 1
    return "".join(out)


def _sanitize_java(source: str) -> str:
    out = list(source)
    n = len(source)
    idx = 0
    while idx < n:
        two = source[idx : idx + 2]
        if two == "//":
            nl = source.find("\n", idx + 2)
            end = n if nl == -1 else nl
            _blank_range(out, idx, end)
            idx = end
            continue
        if two == "/*":
            end_c = source.find("*/", idx + 2)
            end = n if end_c == -1 else end_c + 2
            _blank_range(out, idx, end)
            idx = end
            continue
        if source[idx : idx + 3] == '"""':
            start = idx
            idx += 3
            while idx < n:
                if source[idx] == "\\":
                    idx += 2
                    continue
                if source[idx : idx + 3] == '"""':
                    idx += 3
                    break
                idx += 1
            _blank_as_quoted_placeholder(out, start, idx)
            continue
        ch = source[idx]
        if ch in ('"', "'"):
            q_end = _try_scan_single_line_quote(
                source, idx, ch, allow_escaped_newline=False
            )
            if q_end is not None:
                _blank_as_quoted_placeholder(out, idx, q_end)
                idx = q_end
                continue
            idx += 1
            continue
        idx += 1
    return "".join(out)


# ---------------------------------------------------------------------------
# Balanced delimiter & signature skippers
# ---------------------------------------------------------------------------


def _skip_ws(clean: str, pos: int, limit: int | None = None) -> int:
    end = len(clean) if limit is None else limit
    while pos < end and clean[pos].isspace():
        pos += 1
    return pos


def _skip_ws_no_nl(clean: str, pos: int, limit: int | None = None) -> int:
    end = len(clean) if limit is None else limit
    while pos < end and clean[pos] in (" ", "\t", "\r"):
        pos += 1
    return pos


def _skip_balanced(
    clean: str, pos: int, open_ch: str, close_ch: str, limit: int | None = None
) -> int:
    end = len(clean) if limit is None else limit
    if pos >= end or clean[pos] != open_ch:
        return pos
    depth = 1
    pos += 1
    while pos < end and depth > 0:
        ch = clean[pos]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
        pos += 1
    return pos


def _skip_angles(clean: str, pos: int, limit: int | None = None) -> int:
    end = len(clean) if limit is None else limit
    if pos >= end or clean[pos] != "<":
        return pos
    depth = 1
    pos += 1
    while pos < end and depth > 0:
        two = clean[pos : pos + 2]
        if two in ("=>", "->"):
            pos += 2
            continue
        ch = clean[pos]
        if ch == "{":
            pos = _skip_balanced(clean, pos, "{", "}", end)
            continue
        if ch == "(":
            pos = _skip_balanced(clean, pos, "(", ")", end)
            continue
        if ch == "[":
            pos = _skip_balanced(clean, pos, "[", "]", end)
            continue
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        pos += 1
    return pos


# ---------------------------------------------------------------------------
# TypeScript / JavaScript / TSX / JSX scanner
# ---------------------------------------------------------------------------


def _has_top_level_colon(clean: str, start: int, end: int) -> bool:
    """Return True if `:` appears at delimiter depth 0 inside `clean[start:end]`."""
    idx = start
    while idx < end:
        ch = clean[idx]
        if ch == "{":
            idx = _skip_balanced(clean, idx, "{", "}", end)
            continue
        if ch == "(":
            idx = _skip_balanced(clean, idx, "(", ")", end)
            continue
        if ch == "[":
            idx = _skip_balanced(clean, idx, "[", "]", end)
            continue
        if ch == "<":
            idx = _skip_angles(clean, idx, end)
            continue
        if ch == ":":
            return True
        idx += 1
    return False


def _is_ts_infix_type_keyword(
    clean: str, kw_end: int, word: str, limit: int, *, saw_nl: bool
) -> bool:
    """Return True only when `is` or `extends` continues a TS type (not a `semi: false` method)."""
    if saw_nl or kw_end >= limit or not clean[kw_end].isspace():
        return False
    after_kw = _skip_ws(clean, kw_end, limit)
    if after_kw >= limit or clean[after_kw] in (";", "=", ":"):
        return False
    if clean[after_kw] == "<":
        p_after_ang = _skip_ws(clean, _skip_angles(clean, after_kw, limit), limit)
        if p_after_ang < limit and clean[p_after_ang] == "(":
            p_after_par = _skip_ws(
                clean, _skip_balanced(clean, p_after_ang, "(", ")", limit), limit
            )
            return clean[p_after_par : p_after_par + 2] == "=>"
        return False
    if clean[after_kw] == "(":
        end_par = _skip_balanced(clean, after_kw, "(", ")", limit)
        p_after_par = _skip_ws(clean, end_par, limit)
        if clean[p_after_par : p_after_par + 2] == "=>":
            return True
        next_ch = clean[p_after_par : p_after_par + 1]
        if word == "extends":
            return next_ch in ("?", "|", "&", "[", ".")
        return (
            word == "is"
            and next_ch != ":"
            and not _has_top_level_colon(
                clean, after_kw + 1, max(after_kw + 1, end_par - 1)
            )
        )
    return True


def _skip_ts_type_annotation(
    clean: str,
    pos: int,
    limit: int,
    *,
    allow_top_level_fat_arrow: bool,
) -> int:
    """Advance past a TypeScript `: Type` annotation (starting right after `:`)."""
    expect_type = True
    last_end = pos
    while pos < limit:
        ws_start = pos
        pos = _skip_ws(clean, pos, limit)
        saw_nl = "\n" in clean[ws_start:pos]
        if pos >= limit:
            break
        two = clean[pos : pos + 2]
        if two == "=>":
            if not allow_top_level_fat_arrow:
                return last_end
            pos += 2
            last_end = pos
            expect_type = True
            continue
        ch = clean[pos]
        if ch in (";", ",", "@"):
            return last_end
        if ch == "=" and two != "=>":
            return last_end
        if ch == "{":
            if expect_type:
                pos = _skip_balanced(clean, pos, "{", "}", limit)
                last_end = pos
                expect_type = False
                continue
            return last_end
        if ch == "(":
            if not expect_type:
                return last_end
            pos = _skip_balanced(clean, pos, "(", ")", limit)
            last_end = pos
            expect_type = False
            continue
        if ch == "[":
            if not expect_type and saw_nl:
                return last_end
            pos = _skip_balanced(clean, pos, "[", "]", limit)
            last_end = pos
            expect_type = False
            continue
        if ch == "<":
            if not expect_type and saw_nl:
                return last_end
            pos = _skip_angles(clean, pos, limit)
            last_end = pos
            continue
        if ch in "|&?:":
            pos += 1
            last_end = pos
            expect_type = True
            continue
        if ch == ".":
            pos += 1
            last_end = pos
            expect_type = True
            continue
        if ch == '"':
            if not expect_type:
                return last_end
            end_q = clean.find('"', pos + 1)
            pos = limit if end_q == -1 else end_q + 1
            last_end = pos
            expect_type = False
            continue
        m_ident = JS_IDENT_RE.match(clean, pos)
        if m_ident:
            word = m_ident.group(0)
            if not expect_type:
                if word in ("extends", "is") and _is_ts_infix_type_keyword(
                    clean, m_ident.end(), word, limit, saw_nl=saw_nl
                ):
                    pos = m_ident.end()
                    last_end = pos
                    expect_type = True
                    continue
                return last_end
            pos = m_ident.end()
            if word == "import":
                p_paren = _skip_ws(clean, pos, limit)
                if p_paren < limit and clean[p_paren] == "(":
                    pos = _skip_balanced(clean, p_paren, "(", ")", limit)
                last_end = pos
                expect_type = False
                continue
            last_end = pos
            expect_type = word in _TS_TYPE_PREFIX_KEYWORDS
            continue
        if expect_type and (ch == "-" or ch.isdigit()):
            pos += 1
            while pos < limit and (clean[pos].isalnum() or clean[pos] in "._"):
                pos += 1
            last_end = pos
            expect_type = False
            continue
        break
    return last_end


def _scan_ts_type_rhs(clean: str, pos: int, limit: int) -> tuple[int, int]:
    """Scan `type Foo = <RHS>[;]` starting right after `=`. Returns `(end_offset, next_pos)`."""
    expect_atom = True
    last_end = pos
    while pos < limit:
        ws_start = pos
        pos = _skip_ws(clean, pos, limit)
        saw_nl = "\n" in clean[ws_start:pos]
        if pos >= limit:
            break
        ch = clean[pos]
        if ch == ";":
            return pos, pos + 1
        if saw_nl and not expect_atom and ch not in "|&?:.[<":
            m_kw = JS_IDENT_RE.match(clean, pos)
            if not (m_kw and m_kw.group(0) in ("extends", "is")):
                return last_end, pos
        if ch == "{":
            end_b = _skip_balanced(clean, pos, "{", "}", limit)
            last_end = end_b - 1
            pos = end_b
            expect_atom = False
            continue
        if ch == "(":
            end_p = _skip_balanced(clean, pos, "(", ")", limit)
            last_end = end_p - 1
            pos = end_p
            expect_atom = False
            continue
        if ch == "[":
            end_k = _skip_balanced(clean, pos, "[", "]", limit)
            last_end = end_k - 1
            pos = end_k
            expect_atom = False
            continue
        if ch == "<":
            end_a = _skip_angles(clean, pos, limit)
            last_end = end_a - 1
            pos = end_a
            continue
        if clean[pos : pos + 2] == "=>":
            last_end = pos + 1
            pos += 2
            expect_atom = True
            continue
        if ch in "|&?:":
            last_end = pos
            pos += 1
            expect_atom = True
            continue
        if ch == '"':
            end_q = clean.find('"', pos + 1)
            pos = limit if end_q == -1 else end_q + 1
            last_end = pos - 1
            expect_atom = False
            continue
        m_ident = JS_IDENT_RE.match(clean, pos)
        if m_ident:
            word = m_ident.group(0)
            pos = m_ident.end()
            last_end = pos - 1
            expect_atom = word in _TS_TYPE_PREFIX_KEYWORDS
            continue
        last_end = pos
        pos += 1
        expect_atom = False
    return last_end, pos


_TS_CALL_TYPE_ALLOWED_PAREN_PREFIX = frozenset(
    {
        "import",
        "new",
        "typeof",
        "keyof",
        "readonly",
        "infer",
        "extends",
        "is",
        "in",
        "as",
        "out",
        "asserts",
        "unique",
        "abstract",
    }
)
_TS_CALL_TYPE_INFIX_WORDS = frozenset({"extends", "is", "in", "as"})
_TS_CALL_TYPE_DISALLOWED_KEYWORDS = frozenset(
    {
        "function",
        "class",
        "const",
        "let",
        "var",
        "interface",
        "enum",
        "namespace",
        "return",
        "export",
        "async",
        "throw",
        "if",
        "for",
        "while",
        "switch",
        "try",
        "private",
        "public",
        "protected",
        "static",
        "declare",
    }
)
_TS_CALL_TYPE_BAD_TWO_CHAR = frozenset(
    {"&&", "||", "==", "!=", "<=", ">=", "<<", "++", "--", "**"}
)


def _try_skip_ts_call_type_args(clean: str, pos: int, limit: int) -> int | None:
    """Scan call-site `<TypeArgs>` when followed by `(`, or return None on expression `<`."""
    if pos >= limit or clean[pos] != "<":
        return None
    depth = 1
    pos += 1
    saw_extends = False
    saw_token = False
    prev_ident = ""
    while pos < limit and depth > 0:
        pos = _skip_ws(clean, pos, limit)
        if pos >= limit:
            return None
        two = clean[pos : pos + 2]
        if two == "=>":
            pos += 2
            saw_token = True
            prev_ident = ""
            continue
        if two in _TS_CALL_TYPE_BAD_TWO_CHAR:
            return None
        ch = clean[pos]
        if ch in (";", "=", "+", "*", "/", "%", "!", "~", "^", "@"):
            return None
        if ch in ("?", ":") and not saw_extends:
            return None
        if ch == "(":
            if prev_ident and prev_ident not in _TS_CALL_TYPE_ALLOWED_PAREN_PREFIX:
                return None
            pos = _skip_balanced(clean, pos, "(", ")", limit)
            saw_token = True
            prev_ident = ""
            continue
        if ch == "{":
            pos = _skip_balanced(clean, pos, "{", "}", limit)
            saw_token = True
            prev_ident = ""
            continue
        if ch == "[":
            pos = _skip_balanced(clean, pos, "[", "]", limit)
            saw_token = True
            prev_ident = ""
            continue
        if ch == '"':
            end_q = clean.find('"', pos + 1, limit)
            if end_q == -1:
                return None
            pos = end_q + 1
            saw_token = True
            prev_ident = ""
            continue
        if ch == "<":
            depth += 1
            pos += 1
            saw_token = True
            prev_ident = ""
            continue
        if ch == ">":
            depth -= 1
            pos += 1
            prev_ident = ""
            continue
        m_ident = JS_IDENT_RE.match(clean, pos)
        if m_ident:
            word = m_ident.group(0)
            if word in _TS_CALL_TYPE_DISALLOWED_KEYWORDS:
                return None
            if (
                prev_ident
                and prev_ident not in _TS_CALL_TYPE_ALLOWED_PAREN_PREFIX
                and word not in _TS_CALL_TYPE_INFIX_WORDS
            ):
                return None
            if word == "extends":
                saw_extends = True
            saw_token = True
            prev_ident = word
            pos = m_ident.end()
            continue
        saw_token = True
        prev_ident = ""
        pos += 1
    if depth != 0 or not saw_token:
        return None
    after_ws = _skip_ws(clean, pos, limit)
    if after_ws < limit and clean[after_ws] == "(":
        return pos
    return None


def _is_ts_func_initializer(clean: str, pos: int, limit: int) -> bool:
    """Return True if expression at `pos` (right after `=`) is a function, arrow function, or React memo/forwardRef wrapper."""
    p = _skip_ws(clean, pos, limit)
    if p >= limit:
        return False
    m = JS_IDENT_RE.match(clean, p)
    if m and m.group(0) == "async":
        p = _skip_ws(clean, m.end(), limit)
        m = JS_IDENT_RE.match(clean, p)
    if m and m.group(0) == "function":
        return True
    if m:
        after_ident = _skip_ws(clean, m.end(), limit)
        if clean[after_ident : after_ident + 2] == "=>":
            return True
        callee = m.group(0)
        after_callee = after_ident
        if callee == "React" and after_callee < limit and clean[after_callee] == ".":
            p_prop = _skip_ws(clean, after_callee + 1, limit)
            m_prop = JS_IDENT_RE.match(clean, p_prop)
            if m_prop:
                callee = m_prop.group(0)
                after_callee = _skip_ws(clean, m_prop.end(), limit)
            else:
                callee = ""
        if callee in ("memo", "forwardRef"):
            if after_callee < limit and clean[after_callee] == "<":
                after_type_args = _try_skip_ts_call_type_args(
                    clean, after_callee, limit
                )
                if after_type_args is None:
                    return False
                after_callee = _skip_ws(clean, after_type_args, limit)
            if after_callee < limit and clean[after_callee] == "(":
                return True
    if p < limit and clean[p] == "<":
        p = _skip_ws(clean, _skip_angles(clean, p, limit), limit)
    if p < limit and clean[p] == "(":
        p = _skip_ws(clean, _skip_balanced(clean, p, "(", ")", limit), limit)
        if p < limit and clean[p] == ":":
            p = _skip_ws(
                clean,
                _skip_ts_type_annotation(
                    clean, p + 1, limit, allow_top_level_fat_arrow=False
                ),
                limit,
            )
        if clean[p : p + 2] == "=>":
            return True
    return False


def _scan_ts_initializer(clean: str, pos: int, limit: int) -> tuple[int, int]:
    """Scan a `const`/`field` initializer expression to `,`, `;`, or ASI boundary."""
    expect_cont = True
    last_end = pos
    while pos < limit:
        ws_start = pos
        pos = _skip_ws(clean, pos, limit)
        saw_nl = "\n" in clean[ws_start:pos]
        if pos >= limit:
            break
        ch = clean[pos]
        if ch in (";", ","):
            return last_end, pos
        if not expect_cont and ch == "@":
            return last_end, pos
        type_args_end = (
            _try_skip_ts_call_type_args(clean, pos, limit)
            if (not expect_cont and ch == "<")
            else None
        )
        if (
            saw_nl
            and not expect_cont
            and type_args_end is None
            and ch not in ".([?+-*|&:"
        ):
            m_kw = JS_IDENT_RE.match(clean, pos)
            if not (m_kw and m_kw.group(0) in {"as", "satisfies", "in", "instanceof"}):
                return last_end, pos
        if type_args_end is not None:
            last_end = type_args_end - 1
            pos = type_args_end
            expect_cont = False
            continue
        if ch == "{":
            end_b = _skip_balanced(clean, pos, "{", "}", limit)
            last_end = end_b - 1
            pos = end_b
            expect_cont = False
            continue
        if ch == "(":
            end_p = _skip_balanced(clean, pos, "(", ")", limit)
            last_end = end_p - 1
            pos = end_p
            expect_cont = False
            continue
        if ch == "[":
            end_k = _skip_balanced(clean, pos, "[", "]", limit)
            last_end = end_k - 1
            pos = end_k
            expect_cont = False
            continue
        if clean[pos : pos + 2] == "/>":
            last_end = pos + 1
            pos += 2
            expect_cont = False
            continue
        if clean[pos : pos + 2] == "</":
            gt_pos = pos + 2
            while gt_pos < limit and (
                clean[gt_pos].isalnum()
                or clean[gt_pos] in ("_", "$", ".", "-", ":")
                or clean[gt_pos].isspace()
            ):
                gt_pos += 1
            if gt_pos < limit and clean[gt_pos] == ">":
                last_end = gt_pos
                pos = gt_pos + 1
                expect_cont = False
                continue
        if clean[pos : pos + 2] == "=>":
            last_end = pos + 1
            pos += 2
            expect_cont = True
            continue
        if ch in ".=+-*/%|&?:!~^<>":
            last_end = pos
            pos += 1
            expect_cont = True
            continue
        if ch == '"':
            end_q = clean.find('"', pos + 1)
            pos = limit if end_q == -1 else end_q + 1
            last_end = pos - 1
            expect_cont = False
            continue
        m_ident = JS_IDENT_RE.match(clean, pos)
        if m_ident:
            word = m_ident.group(0)
            if not expect_cont:
                if word in {"as", "satisfies"}:
                    pos = _skip_ts_type_annotation(
                        clean, m_ident.end(), limit, allow_top_level_fat_arrow=True
                    )
                    last_end = max(last_end, pos - 1)
                    expect_cont = False
                    continue
                if word in {"in", "instanceof"}:
                    pos = m_ident.end()
                    last_end = pos - 1
                    expect_cont = True
                    continue
                return last_end, pos
            if word == "function":
                p = _skip_ws(clean, m_ident.end(), limit)
                if p < limit and clean[p] == "*":
                    p = _skip_ws(clean, p + 1, limit)
                m_fn = JS_IDENT_RE.match(clean, p)
                if m_fn:
                    p = _skip_ws(clean, m_fn.end(), limit)
                if p < limit and clean[p] == "<":
                    p = _skip_ws(clean, _skip_angles(clean, p, limit), limit)
                if p < limit and clean[p] == "(":
                    p = _skip_ws(clean, _skip_balanced(clean, p, "(", ")", limit), limit)
                if p < limit and clean[p] == ":":
                    p = _skip_ws(
                        clean,
                        _skip_ts_type_annotation(
                            clean, p + 1, limit, allow_top_level_fat_arrow=True
                        ),
                        limit,
                    )
                if p < limit and clean[p] == "{":
                    p = _skip_balanced(clean, p, "{", "}", limit)
                pos = p
                last_end = max(last_end, pos - 1)
                expect_cont = False
                continue
            pos = m_ident.end()
            last_end = pos - 1
            expect_cont = word in {"async", "await", "new", "typeof", "void", "return", "delete"}
            continue
        last_end = pos
        pos += 1
        expect_cont = False
    return last_end, pos


def _skip_decorator(clean: str, pos: int, limit: int) -> int:
    """Advance past `@Decorator` or `@ns.Decorator<T>(...)` starting at `@`."""
    pos += 1
    while pos < limit:
        pos = _skip_ws_no_nl(clean, pos, limit)
        m = JS_IDENT_RE.match(clean, pos)
        if not m:
            break
        pos = m.end()
        pos = _skip_ws_no_nl(clean, pos, limit)
        if pos < limit and clean[pos] == ".":
            pos += 1
            continue
        break
    pos = _skip_ws_no_nl(clean, pos, limit)
    if pos < limit and clean[pos] == "<":
        pos = _skip_angles(clean, pos, limit)
    pos = _skip_ws_no_nl(clean, pos, limit)
    if pos < limit and clean[pos] == "(":
        pos = _skip_balanced(clean, pos, "(", ")", limit)
    return pos


def _scan_ts_class_body(
    clean: str,
    start: int,
    limit: int,
    cls_name: str,
    lines: _LineTable,
    symbols: dict[str, list[tuple[int, int]]],
    *,
    enclosing_ns: str | None = None,
) -> None:
    pos = start
    decor_start: int | None = None
    while pos < limit:
        pos = _skip_ws(clean, pos, limit)
        if pos >= limit:
            break
        ch = clean[pos]
        if ch == ";":
            decor_start = None
            pos += 1
            continue
        if ch == "@":
            if decor_start is None:
                decor_start = pos
            pos = _skip_decorator(clean, pos, limit)
            continue

        member_start = decor_start if decor_start is not None else pos
        while pos < limit:
            m_mod = JS_IDENT_RE.match(clean, pos)
            if not m_mod or m_mod.group(0) not in _TS_CLASS_MODIFIERS:
                break
            after_mod = _skip_ws(clean, m_mod.end(), limit)
            if m_mod.group(0) == "static" and after_mod < limit and clean[after_mod] == "{":
                pos = _skip_balanced(clean, after_mod, "{", "}", limit)
                decor_start = None
                member_start = -1
                break
            if after_mod < limit and clean[after_mod] in ("(", "<", ":", "=", ";", "?"):
                break
            pos = after_mod
        if member_start == -1 or pos >= limit:
            continue

        m_acc = JS_IDENT_RE.match(clean, pos)
        if m_acc and m_acc.group(0) in ("get", "set"):
            after_acc = _skip_ws(clean, m_acc.end(), limit)
            if after_acc < limit and clean[after_acc] not in ("(", "<", ":", "=", ";", "?"):
                pos = after_acc

        if pos < limit and clean[pos] == "*":
            pos = _skip_ws(clean, pos + 1, limit)

        if pos < limit and clean[pos] == "[":
            pos = _skip_balanced(clean, pos, "[", "]", limit)
            pos = _skip_ws(clean, pos, limit)
            if pos < limit and clean[pos] == "<":
                pos = _skip_ws(clean, _skip_angles(clean, pos, limit), limit)
            if pos < limit and clean[pos] == "(":
                pos = _skip_ws(clean, _skip_balanced(clean, pos, "(", ")", limit), limit)
                if pos < limit and clean[pos] == ":":
                    pos = _skip_ws(
                        clean,
                        _skip_ts_type_annotation(
                            clean, pos + 1, limit, allow_top_level_fat_arrow=True
                        ),
                        limit,
                    )
                if pos < limit and clean[pos] == "{":
                    pos = _skip_balanced(clean, pos, "{", "}", limit)
            decor_start = None
            continue

        if pos < limit and clean[pos] == "#":
            pos += 1

        m_name = JS_IDENT_RE.match(clean, pos)
        if not m_name:
            if clean[pos] == "{":
                pos = _skip_balanced(clean, pos, "{", "}", limit)
            elif clean[pos] == "(":
                pos = _skip_balanced(clean, pos, "(", ")", limit)
            else:
                pos += 1
            decor_start = None
            continue

        mem_name = m_name.group(0)
        pos = _skip_ws(clean, m_name.end(), limit)
        while pos < limit and clean[pos] in ("?", "!"):
            pos = _skip_ws(clean, pos + 1, limit)

        if pos < limit and clean[pos] == "<":
            pos = _skip_ws(clean, _skip_angles(clean, pos, limit), limit)

        if pos < limit and clean[pos] == "(":
            after_sig = _skip_balanced(clean, pos, "(", ")", limit)
            pos = _skip_ws(clean, after_sig, limit)
            if pos < limit and clean[pos] == ":":
                after_sig = _skip_ts_type_annotation(
                    clean, pos + 1, limit, allow_top_level_fat_arrow=True
                )
                pos = _skip_ws(clean, after_sig, limit)
            if pos < limit and clean[pos] == "{":
                body_end = _skip_balanced(clean, pos, "{", "}", limit)
                mem_end = body_end - 1
                pos = body_end
            elif pos < limit and clean[pos] == ";":
                mem_end = pos
                pos += 1
            else:
                mem_end = max(member_start, after_sig - 1)
            span = (lines.line_at(member_start), lines.line_at(mem_end))
            _record_symbol(symbols, mem_name, span)
            if cls_name:
                _record_symbol(symbols, f"{cls_name}.{mem_name}", span)
                if enclosing_ns:
                    _record_symbol(symbols, f"{enclosing_ns}.{cls_name}.{mem_name}", span)
            decor_start = None
            continue

        if pos < limit and clean[pos] == ":":
            pos = _skip_ws(
                clean,
                _skip_ts_type_annotation(
                    clean, pos + 1, limit, allow_top_level_fat_arrow=True
                ),
                limit,
            )

        if pos < limit and clean[pos] == "=":
            rhs_start = pos + 1
            is_fn = _is_ts_func_initializer(clean, rhs_start, limit)
            mem_end, pos = _scan_ts_initializer(clean, rhs_start, limit)
            if pos < limit and clean[pos] == ";":
                mem_end = pos
                pos += 1
            if is_fn or UPPER_CONST_RE.match(mem_name):
                span = (lines.line_at(member_start), lines.line_at(mem_end))
                _record_symbol(symbols, mem_name, span)
                if cls_name:
                    _record_symbol(symbols, f"{cls_name}.{mem_name}", span)
                    if enclosing_ns:
                        _record_symbol(symbols, f"{enclosing_ns}.{cls_name}.{mem_name}", span)
            decor_start = None
            continue

        if pos < limit and clean[pos] == ";":
            pos += 1
        decor_start = None


def _scan_ts_scope(
    clean: str,
    start: int,
    limit: int,
    enclosing_ns: str | None,
    lines: _LineTable,
    symbols: dict[str, list[tuple[int, int]]],
) -> None:
    pos = start
    decor_start: int | None = None

    def _record_scoped(name: str, span: tuple[int, int]) -> None:
        _record_symbol(symbols, name, span)
        if enclosing_ns:
            _record_symbol(symbols, f"{enclosing_ns}.{name}", span)

    while pos < limit:
        pos = _skip_ws(clean, pos, limit)
        if pos >= limit:
            break
        ch = clean[pos]
        if ch == ";":
            decor_start = None
            pos += 1
            continue
        if ch == "@":
            if decor_start is None:
                decor_start = pos
            pos = _skip_decorator(clean, pos, limit)
            continue

        m_word = JS_IDENT_RE.match(clean, pos)
        if not m_word:
            decor_start = None
            if ch == "{":
                pos = _skip_balanced(clean, pos, "{", "}", limit)
            elif ch == "(":
                pos = _skip_balanced(clean, pos, "(", ")", limit)
            elif ch == "[":
                pos = _skip_balanced(clean, pos, "[", "]", limit)
            else:
                pos += 1
            continue

        decl_start = decor_start if decor_start is not None else pos
        kw = m_word.group(0)
        p = m_word.end()
        while kw in _TS_TOP_MODIFIERS:
            p = _skip_ws(clean, p, limit)
            m_next = JS_IDENT_RE.match(clean, p)
            if not m_next:
                kw = ""
                break
            kw = m_next.group(0)
            p = m_next.end()

        if kw == "const":
            p_after_const = _skip_ws(clean, p, limit)
            m_enum = JS_IDENT_RE.match(clean, p_after_const)
            if m_enum and m_enum.group(0) == "enum":
                kw = "enum"
                p = m_enum.end()

        if kw == "function":
            pos = _skip_ws(clean, p, limit)
            if pos < limit and clean[pos] == "*":
                pos = _skip_ws(clean, pos + 1, limit)
            m_fn = JS_IDENT_RE.match(clean, pos)
            fn_name = m_fn.group(0) if m_fn else ""
            after_sig = m_fn.end() if m_fn else pos
            if m_fn:
                pos = _skip_ws(clean, m_fn.end(), limit)
            if pos < limit and clean[pos] == "<":
                after_sig = _skip_angles(clean, pos, limit)
                pos = _skip_ws(clean, after_sig, limit)
            if pos < limit and clean[pos] == "(":
                after_sig = _skip_balanced(clean, pos, "(", ")", limit)
                pos = _skip_ws(clean, after_sig, limit)
            if pos < limit and clean[pos] == ":":
                after_sig = _skip_ts_type_annotation(
                    clean, pos + 1, limit, allow_top_level_fat_arrow=True
                )
                pos = _skip_ws(clean, after_sig, limit)
            if pos < limit and clean[pos] == "{":
                body_end = _skip_balanced(clean, pos, "{", "}", limit)
                end_offset = body_end - 1
                pos = body_end
            elif pos < limit and clean[pos] == ";":
                end_offset = pos
                pos += 1
            else:
                end_offset = max(decl_start, after_sig - 1)
            if fn_name:
                _record_scoped(
                    fn_name,
                    (lines.line_at(decl_start), lines.line_at(end_offset)),
                )
            decor_start = None
            continue

        if kw == "class":
            pos = _skip_ws(clean, p, limit)
            m_cls = JS_IDENT_RE.match(clean, pos)
            cls_name = m_cls.group(0) if m_cls else ""
            if m_cls:
                pos = m_cls.end()
            while pos < limit and clean[pos] != "{":
                if clean[pos] == "<":
                    pos = _skip_angles(clean, pos, limit)
                elif clean[pos] == "(":
                    pos = _skip_balanced(clean, pos, "(", ")", limit)
                elif clean[pos] == ";":
                    break
                else:
                    pos += 1
            if pos < limit and clean[pos] == "{":
                brace_start = pos
                brace_end = _skip_balanced(clean, brace_start, "{", "}", limit)
                if cls_name:
                    _record_scoped(
                        cls_name,
                        (lines.line_at(decl_start), lines.line_at(brace_end - 1)),
                    )
                _scan_ts_class_body(
                    clean,
                    brace_start + 1,
                    brace_end - 1,
                    cls_name,
                    lines,
                    symbols,
                    enclosing_ns=enclosing_ns,
                )
                pos = brace_end
            decor_start = None
            continue

        if kw in ("namespace", "module"):
            p_ns = _skip_ws(clean, p, limit)
            if p_ns < limit and clean[p_ns] == '"':
                end_q = clean.find('"', p_ns + 1, limit)
                pos = limit if end_q == -1 else _skip_ws(clean, end_q + 1, limit)
                if pos < limit and clean[pos] == "{":
                    pos = _skip_balanced(clean, pos, "{", "}", limit)
                elif pos < limit and clean[pos] == ";":
                    pos += 1
                decor_start = None
                continue
            m_ns = JS_IDENT_RE.match(clean, p_ns)
            if m_ns:
                ns_parts = [m_ns.group(0)]
                p_cur = m_ns.end()
                while True:
                    p_dot = _skip_ws(clean, p_cur, limit)
                    if p_dot < limit and clean[p_dot] == ".":
                        p_seg = _skip_ws(clean, p_dot + 1, limit)
                        m_seg = JS_IDENT_RE.match(clean, p_seg)
                        if m_seg:
                            ns_parts.append(m_seg.group(0))
                            p_cur = m_seg.end()
                            continue
                    break
                p_after_ns = _skip_ws(clean, p_cur, limit)
                ns_name = ".".join(ns_parts)
                full_ns = f"{enclosing_ns}.{ns_name}" if enclosing_ns else ns_name
                if p_after_ns < limit and clean[p_after_ns] == "{":
                    brace_start = p_after_ns
                    brace_end = _skip_balanced(clean, brace_start, "{", "}", limit)
                    _record_scoped(
                        ns_name,
                        (lines.line_at(decl_start), lines.line_at(brace_end - 1)),
                    )
                    _scan_ts_scope(
                        clean, brace_start + 1, brace_end - 1, full_ns, lines, symbols
                    )
                    pos = brace_end
                    decor_start = None
                    continue
                if kw == "namespace" and p_after_ns < limit and clean[p_after_ns] == ";":
                    _record_scoped(
                        ns_name,
                        (lines.line_at(decl_start), lines.line_at(p_after_ns)),
                    )
                    pos = p_after_ns + 1
                    decor_start = None
                    continue
            pos = p
            decor_start = None
            continue

        if kw in ("interface", "enum"):
            pos = _skip_ws(clean, p, limit)
            m_name = JS_IDENT_RE.match(clean, pos)
            name = m_name.group(0) if m_name else ""
            if m_name:
                pos = m_name.end()
            while pos < limit and clean[pos] != "{":
                if clean[pos] == "<":
                    pos = _skip_angles(clean, pos, limit)
                elif clean[pos] == ";":
                    break
                else:
                    pos += 1
            if pos < limit and clean[pos] == "{":
                brace_end = _skip_balanced(clean, pos, "{", "}", limit)
                if name:
                    _record_scoped(
                        name,
                        (lines.line_at(decl_start), lines.line_at(brace_end - 1)),
                    )
                pos = brace_end
            decor_start = None
            continue

        if kw == "type":
            pos_name = _skip_ws(clean, p, limit)
            m_tname = JS_IDENT_RE.match(clean, pos_name)
            if m_tname:
                after_name = _skip_ws(clean, m_tname.end(), limit)
                if after_name < limit and clean[after_name] == "<":
                    after_name = _skip_ws(clean, _skip_angles(clean, after_name, limit), limit)
                if (
                    after_name < limit
                    and clean[after_name] == "="
                    and clean[after_name : after_name + 2] != "=>"
                ):
                    end_offset, pos = _scan_ts_type_rhs(clean, after_name + 1, limit)
                    _record_scoped(
                        m_tname.group(0),
                        (lines.line_at(decl_start), lines.line_at(end_offset)),
                    )
                    decor_start = None
                    continue
            pos = p
            decor_start = None
            continue

        if kw in ("const", "let", "var"):
            pos = _skip_ws(clean, p, limit)
            item_start = decl_start
            while pos < limit:
                pos = _skip_ws(clean, pos, limit)
                if pos >= limit:
                    break
                if clean[pos] in ("{", "["):
                    close_ch = "}" if clean[pos] == "{" else "]"
                    pos = _skip_ws(
                        clean, _skip_balanced(clean, pos, clean[pos], close_ch, limit), limit
                    )
                    if pos < limit and clean[pos] == ":":
                        pos = _skip_ws(
                            clean,
                            _skip_ts_type_annotation(
                                clean, pos + 1, limit, allow_top_level_fat_arrow=True
                            ),
                            limit,
                        )
                    if pos < limit and clean[pos] == "=":
                        _, pos = _scan_ts_initializer(clean, pos + 1, limit)
                else:
                    m_vname = JS_IDENT_RE.match(clean, pos)
                    if not m_vname:
                        break
                    vname = m_vname.group(0)
                    end_offset = m_vname.end() - 1
                    pos = _skip_ws(clean, m_vname.end(), limit)
                    if pos < limit and clean[pos] == "!":
                        end_offset = pos
                        pos = _skip_ws(clean, pos + 1, limit)
                    if pos < limit and clean[pos] == ":":
                        after_type = _skip_ts_type_annotation(
                            clean, pos + 1, limit, allow_top_level_fat_arrow=True
                        )
                        end_offset = max(end_offset, after_type - 1)
                        pos = _skip_ws(clean, after_type, limit)
                    is_fn = False
                    if pos < limit and clean[pos] == "=":
                        rhs_pos = pos + 1
                        is_fn = _is_ts_func_initializer(clean, rhs_pos, limit)
                        end_offset, pos = _scan_ts_initializer(clean, rhs_pos, limit)
                    if pos < limit and clean[pos] == ";":
                        end_offset = pos
                    if (
                        UPPER_CONST_RE.match(vname)
                        or PASCAL_IDENT_RE.match(vname)
                        or is_fn
                    ):
                        _record_scoped(
                            vname,
                            (lines.line_at(item_start), lines.line_at(end_offset)),
                        )
                if pos < limit and clean[pos] == ",":
                    pos = _skip_ws(clean, pos + 1, limit)
                    item_start = pos
                    continue
                if pos < limit and clean[pos] == ";":
                    pos += 1
                break
            decor_start = None
            continue

        pos = max(p, pos + 1)
        decor_start = None


def _index_ts_js(source: str) -> SymbolIndex:
    clean = _sanitize_js_ts(source)
    lines = _LineTable(clean)
    symbols: dict[str, list[tuple[int, int]]] = {}
    _scan_ts_scope(clean, 0, len(clean), None, lines, symbols)
    return SymbolIndex(symbols=symbols, parse_error=None)


# ---------------------------------------------------------------------------
# Go scanner
# ---------------------------------------------------------------------------


def _extract_go_receiver_type(recv_inner: str) -> str | None:
    stripped: list[str] = []
    idx = 0
    n = len(recv_inner)
    while idx < n:
        if recv_inner[idx] == "[":
            idx = _skip_balanced(recv_inner, idx, "[", "]", n)
            continue
        stripped.append(recv_inner[idx])
        idx += 1
    idents = STD_IDENT_RE.findall("".join(stripped))
    return idents[-1] if idents else None


def _parse_go_type_spec(
    clean: str,
    pos: int,
    limit: int,
    decl_start: int,
    lines: _LineTable,
    symbols: dict[str, list[tuple[int, int]]],
) -> int:
    pos = _skip_ws(clean, pos, limit)
    m_name = STD_IDENT_RE.match(clean, pos)
    if not m_name:
        return min(limit, pos + 1)
    t_name = m_name.group(0)
    pos = m_name.end()
    spec_end = pos - 1

    pos = _skip_ws_no_nl(clean, pos, limit)
    if pos < limit and clean[pos] == "[":
        pos = _skip_balanced(clean, pos, "[", "]", limit)
        spec_end = pos - 1
        pos = _skip_ws_no_nl(clean, pos, limit)
    if pos < limit and clean[pos] == "=":
        pos = _skip_ws_no_nl(clean, pos + 1, limit)

    while pos < limit and clean[pos] not in ("\n", ";"):
        ch = clean[pos]
        if ch == "{":
            brace_end = _skip_balanced(clean, pos, "{", "}", limit)
            spec_end = brace_end - 1
            pos = brace_end
            break
        if ch == "(":
            pos = _skip_balanced(clean, pos, "(", ")", limit)
            spec_end = pos - 1
            continue
        if ch == "[":
            pos = _skip_balanced(clean, pos, "[", "]", limit)
            spec_end = pos - 1
            continue
        if not ch.isspace():
            spec_end = pos
        pos += 1

    _record_symbol(
        symbols,
        t_name,
        (lines.line_at(decl_start), lines.line_at(spec_end)),
    )
    return pos


def _parse_go_const_spec(
    clean: str,
    pos: int,
    limit: int,
    decl_start: int | None,
    lines: _LineTable,
    symbols: dict[str, list[tuple[int, int]]],
) -> int:
    pos = _skip_ws(clean, pos, limit)
    if pos >= limit:
        return pos
    actual_start = decl_start if decl_start is not None else pos
    names: list[str] = []
    spec_end = pos
    while pos < limit:
        m_name = STD_IDENT_RE.match(clean, pos)
        if not m_name:
            break
        names.append(m_name.group(0))
        pos = m_name.end()
        spec_end = pos - 1
        pos = _skip_ws_no_nl(clean, pos, limit)
        if pos < limit and clean[pos] == ",":
            pos = _skip_ws_no_nl(clean, pos + 1, limit)
            continue
        break

    while pos < limit and clean[pos] not in ("\n", ";"):
        ch = clean[pos]
        if ch in ("(", "{", "["):
            close_ch = {
                "(": ")",
                "{": "}",
                "[": "]",
            }[ch]
            pos = _skip_balanced(clean, pos, ch, close_ch, limit)
            spec_end = pos - 1
            continue
        if not ch.isspace():
            spec_end = pos
        pos += 1

    if names:
        span = (lines.line_at(actual_start), lines.line_at(spec_end))
        for cname in names:
            _record_symbol(symbols, cname, span)
    if pos < limit and clean[pos] in ("\n", ";"):
        pos += 1
    return pos


def _index_go(source: str) -> SymbolIndex:
    clean = _sanitize_go(source)
    lines = _LineTable(clean)
    symbols: dict[str, list[tuple[int, int]]] = {}
    n = len(clean)
    pos = 0

    while pos < n:
        pos = _skip_ws(clean, pos, n)
        if pos >= n:
            break
        ch = clean[pos]
        if ch == ";":
            pos += 1
            continue
        if ch in ("{", "(", "["):
            close_ch = {"{": "}", "(": ")", "[": "]"}[ch]
            pos = _skip_balanced(clean, pos, ch, close_ch, n)
            continue
        m_kw = STD_IDENT_RE.match(clean, pos)
        if not m_kw:
            pos += 1
            continue
        kw = m_kw.group(0)
        kw_start = pos
        pos = m_kw.end()

        if kw == "func":
            pos = _skip_ws_no_nl(clean, pos, n)
            recv_type: str | None = None
            if pos < n and clean[pos] == "(":
                recv_end = _skip_balanced(clean, pos, "(", ")", n)
                recv_type = _extract_go_receiver_type(clean[pos + 1 : recv_end - 1])
                pos = _skip_ws_no_nl(clean, recv_end, n)
            m_fn = STD_IDENT_RE.match(clean, pos)
            if not m_fn:
                continue
            fn_name = m_fn.group(0)
            pos = _skip_ws_no_nl(clean, m_fn.end(), n)
            if pos < n and clean[pos] == "[":
                pos = _skip_ws_no_nl(clean, _skip_balanced(clean, pos, "[", "]", n), n)
            if pos < n and clean[pos] == "(":
                pos = _skip_balanced(clean, pos, "(", ")", n)
            end_offset = pos - 1
            while pos < n and clean[pos] not in ("\n", ";"):
                c = clean[pos]
                if c == "(":
                    pos = _skip_balanced(clean, pos, "(", ")", n)
                    end_offset = pos - 1
                    continue
                if c == "[":
                    pos = _skip_balanced(clean, pos, "[", "]", n)
                    end_offset = pos - 1
                    continue
                m_ret_kw = STD_IDENT_RE.match(clean, pos)
                if m_ret_kw and m_ret_kw.group(0) in ("struct", "interface"):
                    after_kw = _skip_ws_no_nl(clean, m_ret_kw.end(), n)
                    if after_kw < n and clean[after_kw] == "{":
                        pos = _skip_balanced(clean, after_kw, "{", "}", n)
                        end_offset = pos - 1
                        continue
                if c == "{":
                    body_end = _skip_balanced(clean, pos, "{", "}", n)
                    end_offset = body_end - 1
                    pos = body_end
                    break
                if not c.isspace():
                    end_offset = pos
                pos += 1
            span = (lines.line_at(kw_start), lines.line_at(end_offset))
            _record_symbol(symbols, fn_name, span)
            if recv_type:
                _record_symbol(symbols, f"{recv_type}.{fn_name}", span)
            continue

        if kw == "type":
            pos = _skip_ws_no_nl(clean, pos, n)
            if pos < n and clean[pos] == "(":
                grp_end = _skip_balanced(clean, pos, "(", ")", n)
                inner = pos + 1
                inner_limit = grp_end - 1
                while inner < inner_limit:
                    inner = _skip_ws(clean, inner, inner_limit)
                    if inner >= inner_limit:
                        break
                    if clean[inner] == ";":
                        inner += 1
                        continue
                    inner = _parse_go_type_spec(
                        clean, inner, inner_limit, inner, lines, symbols
                    )
                pos = grp_end
            else:
                pos = _parse_go_type_spec(clean, pos, n, kw_start, lines, symbols)
            continue

        if kw in ("const", "var"):
            pos = _skip_ws_no_nl(clean, pos, n)
            if pos < n and clean[pos] == "(":
                grp_end = _skip_balanced(clean, pos, "(", ")", n)
                inner = pos + 1
                inner_limit = grp_end - 1
                while inner < inner_limit:
                    inner = _skip_ws(clean, inner, inner_limit)
                    if inner >= inner_limit:
                        break
                    if clean[inner] == ";":
                        inner += 1
                        continue
                    inner = _parse_go_const_spec(
                        clean, inner, inner_limit, None, lines, symbols
                    )
                pos = grp_end
            else:
                pos = _parse_go_const_spec(clean, pos, n, kw_start, lines, symbols)
            continue

    return SymbolIndex(symbols=symbols, parse_error=None)


# ---------------------------------------------------------------------------
# Rust scanner
# ---------------------------------------------------------------------------


def _extract_rust_impl_target(clean: str, start: int, end: int) -> str | None:
    """Extract the target struct/enum/type identifier from an `impl` header slice."""
    for_after: int | None = None
    where_pos: int | None = None
    idx = start
    while idx < end:
        ch = clean[idx]
        if ch == "<":
            idx = _skip_angles(clean, idx, end)
            continue
        if ch == "(":
            idx = _skip_balanced(clean, idx, "(", ")", end)
            continue
        if ch == "[":
            idx = _skip_balanced(clean, idx, "[", "]", end)
            continue
        m_w = STD_IDENT_RE.match(clean, idx)
        if m_w:
            word = m_w.group(0)
            if word == "where":
                where_pos = idx
                break
            if word == "for":
                for_after = m_w.end()
            idx = m_w.end()
            continue
        idx += 1

    t_start = for_after if for_after is not None else start
    t_end = where_pos if where_pos is not None else end
    buf: list[str] = []
    idx = t_start
    while idx < t_end:
        ch = clean[idx]
        if ch == "<":
            idx = _skip_angles(clean, idx, t_end)
            continue
        if ch == "(":
            idx = _skip_balanced(clean, idx, "(", ")", t_end)
            continue
        if ch == "[":
            idx = _skip_balanced(clean, idx, "[", "]", t_end)
            continue
        buf.append(ch)
        idx += 1
    idents = STD_IDENT_RE.findall("".join(buf))
    return idents[-1] if idents else None


def _scan_rust_items(
    clean: str,
    start: int,
    limit: int,
    impl_target: str | None,
    lines: _LineTable,
    symbols: dict[str, list[tuple[int, int]]],
) -> None:
    pos = start
    attr_start: int | None = None

    while pos < limit:
        pos = _skip_ws(clean, pos, limit)
        if pos >= limit:
            break
        ch = clean[pos]
        if ch == ";":
            attr_start = None
            pos += 1
            continue
        if clean[pos : pos + 3] == "#![":
            pos = _skip_balanced(clean, pos + 2, "[", "]", limit)
            attr_start = None
            continue
        if clean[pos : pos + 2] == "#[":
            if attr_start is None:
                attr_start = pos
            pos = _skip_balanced(clean, pos + 1, "[", "]", limit)
            continue

        m_first = STD_IDENT_RE.match(clean, pos)
        if not m_first:
            attr_start = None
            if ch in ("{", "(", "["):
                close_ch = {"{": "}", "(": ")", "[": "]"}[ch]
                pos = _skip_balanced(clean, pos, ch, close_ch, limit)
            else:
                pos += 1
            continue

        decl_start = attr_start if attr_start is not None else pos
        kw = m_first.group(0)
        p = m_first.end()

        if kw == "macro_rules":
            p_bang = _skip_ws(clean, p, limit)
            if p_bang < limit and clean[p_bang] == "!":
                p_name = _skip_ws(clean, p_bang + 1, limit)
                m_mname = STD_IDENT_RE.match(clean, p_name)
                mac_name = m_mname.group(0) if m_mname else ""
                pos = m_mname.end() if m_mname else p_name
                pos = _skip_ws(clean, pos, limit)
                end_offset = pos
                if pos < limit and clean[pos] in ("{", "(", "["):
                    close_ch = {"{": "}", "(": ")", "[": "]"}[clean[pos]]
                    body_end = _skip_balanced(clean, pos, clean[pos], close_ch, limit)
                    end_offset = body_end - 1
                    pos = _skip_ws_no_nl(clean, body_end, limit)
                    if pos < limit and clean[pos] == ";":
                        end_offset = pos
                        pos += 1
                if mac_name:
                    _record_symbol(
                        symbols,
                        mac_name,
                        (lines.line_at(decl_start), lines.line_at(end_offset)),
                    )
                attr_start = None
                continue

        while True:
            if kw == "pub":
                p = _skip_ws(clean, p, limit)
                if p < limit and clean[p] == "(":
                    p = _skip_ws(clean, _skip_balanced(clean, p, "(", ")", limit), limit)
            elif kw == "extern":
                p = _skip_ws(clean, p, limit)
                if p < limit and clean[p] == '"':
                    end_q = clean.find('"', p + 1)
                    p = _skip_ws(clean, limit if end_q == -1 else end_q + 1, limit)
            elif kw in ("default", "unsafe", "async"):
                p = _skip_ws(clean, p, limit)
            elif kw == "const":
                p_peek = _skip_ws(clean, p, limit)
                m_peek = STD_IDENT_RE.match(clean, p_peek)
                if m_peek and m_peek.group(0) in ("fn", "unsafe", "extern"):
                    p = p_peek
                else:
                    break
            else:
                break
            m_nxt = STD_IDENT_RE.match(clean, p)
            if not m_nxt:
                kw = ""
                break
            kw = m_nxt.group(0)
            p = m_nxt.end()

        if kw == "fn":
            pos = _skip_ws(clean, p, limit)
            m_fn = STD_IDENT_RE.match(clean, pos)
            if not m_fn:
                attr_start = None
                continue
            fn_name = m_fn.group(0)
            pos = _skip_ws(clean, m_fn.end(), limit)
            if pos < limit and clean[pos] == "<":
                pos = _skip_ws(clean, _skip_angles(clean, pos, limit), limit)
            if pos < limit and clean[pos] == "(":
                pos = _skip_balanced(clean, pos, "(", ")", limit)
            while pos < limit and clean[pos] not in ("{", ";"):
                if clean[pos] == "<":
                    pos = _skip_angles(clean, pos, limit)
                elif clean[pos] == "(":
                    pos = _skip_balanced(clean, pos, "(", ")", limit)
                elif clean[pos] == "[":
                    pos = _skip_balanced(clean, pos, "[", "]", limit)
                else:
                    pos += 1
            if pos < limit and clean[pos] == "{":
                body_end = _skip_balanced(clean, pos, "{", "}", limit)
                end_offset = body_end - 1
                pos = body_end
            elif pos < limit and clean[pos] == ";":
                end_offset = pos
                pos += 1
            else:
                end_offset = max(decl_start, pos - 1)
            span = (lines.line_at(decl_start), lines.line_at(end_offset))
            _record_symbol(symbols, fn_name, span)
            if impl_target:
                _record_symbol(symbols, f"{impl_target}.{fn_name}", span)
                _record_symbol(symbols, f"{impl_target}::{fn_name}", span)
            attr_start = None
            continue

        if kw in ("struct", "enum", "union"):
            pos = _skip_ws(clean, p, limit)
            m_name = STD_IDENT_RE.match(clean, pos)
            name = m_name.group(0) if m_name else ""
            if m_name:
                pos = m_name.end()
            while pos < limit and clean[pos] not in ("{", ";"):
                if clean[pos] == "<":
                    pos = _skip_angles(clean, pos, limit)
                elif clean[pos] == "(":
                    pos = _skip_balanced(clean, pos, "(", ")", limit)
                else:
                    pos += 1
            if pos < limit and clean[pos] == "{":
                body_end = _skip_balanced(clean, pos, "{", "}", limit)
                end_offset = body_end - 1
                pos = body_end
            elif pos < limit and clean[pos] == ";":
                end_offset = pos
                pos += 1
            else:
                end_offset = max(decl_start, pos - 1)
            if name:
                _record_symbol(
                    symbols,
                    name,
                    (lines.line_at(decl_start), lines.line_at(end_offset)),
                )
            attr_start = None
            continue

        if kw == "trait":
            pos = _skip_ws(clean, p, limit)
            m_name = STD_IDENT_RE.match(clean, pos)
            name = m_name.group(0) if m_name else ""
            if m_name:
                pos = m_name.end()
            while pos < limit and clean[pos] not in ("{", ";"):
                if clean[pos] == "<":
                    pos = _skip_angles(clean, pos, limit)
                elif clean[pos] == "(":
                    pos = _skip_balanced(clean, pos, "(", ")", limit)
                else:
                    pos += 1
            if pos < limit and clean[pos] == "{":
                body_end = _skip_balanced(clean, pos, "{", "}", limit)
                end_offset = body_end - 1
                pos = body_end
            elif pos < limit and clean[pos] == ";":
                end_offset = pos
                pos += 1
            else:
                end_offset = max(decl_start, pos - 1)
            if name:
                _record_symbol(
                    symbols,
                    name,
                    (lines.line_at(decl_start), lines.line_at(end_offset)),
                )
            attr_start = None
            continue

        if kw == "impl":
            pos = _skip_ws(clean, p, limit)
            if pos < limit and clean[pos] == "<":
                pos = _skip_ws(clean, _skip_angles(clean, pos, limit), limit)
            header_start = pos
            while pos < limit and clean[pos] != "{":
                if clean[pos] == "<":
                    pos = _skip_angles(clean, pos, limit)
                elif clean[pos] == "(":
                    pos = _skip_balanced(clean, pos, "(", ")", limit)
                elif clean[pos] == "[":
                    pos = _skip_balanced(clean, pos, "[", "]", limit)
                elif clean[pos] == ";":
                    break
                else:
                    pos += 1
            if pos < limit and clean[pos] == "{":
                target_name = _extract_rust_impl_target(clean, header_start, pos)
                brace_start = pos
                brace_end = _skip_balanced(clean, brace_start, "{", "}", limit)
                _scan_rust_items(
                    clean, brace_start + 1, brace_end - 1, target_name, lines, symbols
                )
                pos = brace_end
            attr_start = None
            continue

        if kw in ("const", "static", "type"):
            pos = _skip_ws(clean, p, limit)
            m_name = STD_IDENT_RE.match(clean, pos)
            name = m_name.group(0) if m_name else ""
            if m_name:
                pos = m_name.end()
            while pos < limit and clean[pos] != ";":
                if clean[pos] in ("{", "(", "["):
                    close_ch = {"{": "}", "(": ")", "[": "]"}[clean[pos]]
                    pos = _skip_balanced(clean, pos, clean[pos], close_ch, limit)
                else:
                    pos += 1
            end_offset = pos if pos < limit else max(decl_start, pos - 1)
            if pos < limit and clean[pos] == ";":
                pos += 1
            if name and name != "_":
                span = (lines.line_at(decl_start), lines.line_at(end_offset))
                _record_symbol(symbols, name, span)
                if impl_target:
                    _record_symbol(symbols, f"{impl_target}.{name}", span)
                    _record_symbol(symbols, f"{impl_target}::{name}", span)
            attr_start = None
            continue

        if kw == "mod":
            pos = _skip_ws(clean, p, limit)
            m_name = STD_IDENT_RE.match(clean, pos)
            name = m_name.group(0) if m_name else ""
            if m_name:
                pos = _skip_ws(clean, m_name.end(), limit)
            if pos < limit and clean[pos] == "{":
                brace_start = pos
                brace_end = _skip_balanced(clean, brace_start, "{", "}", limit)
                if name:
                    _record_symbol(
                        symbols,
                        name,
                        (lines.line_at(decl_start), lines.line_at(brace_end - 1)),
                    )
                _scan_rust_items(
                    clean, brace_start + 1, brace_end - 1, None, lines, symbols
                )
                pos = brace_end
            elif pos < limit and clean[pos] == ";":
                if name:
                    _record_symbol(
                        symbols,
                        name,
                        (lines.line_at(decl_start), lines.line_at(pos)),
                    )
                pos += 1
            attr_start = None
            continue

        pos = max(p, pos + 1)
        attr_start = None


def _index_rust(source: str) -> SymbolIndex:
    clean = _sanitize_rust(source)
    lines = _LineTable(clean)
    symbols: dict[str, list[tuple[int, int]]] = {}
    _scan_rust_items(clean, 0, len(clean), None, lines, symbols)
    return SymbolIndex(symbols=symbols, parse_error=None)


# ---------------------------------------------------------------------------
# Java scanner
# ---------------------------------------------------------------------------


def _is_java_at_interface(clean: str, at_pos: int, limit: int) -> int | None:
    p = _skip_ws(clean, at_pos + 1, limit)
    m = JS_IDENT_RE.match(clean, p)
    if m and m.group(0) == "interface":
        return m.end()
    return None


def _skip_java_type_ref(clean: str, pos: int, limit: int) -> int:
    """Advance past a Java return/field type expression (including generics and `[]`)."""
    while pos < limit and clean[pos] == "@":
        pos = _skip_ws(clean, _skip_decorator(clean, pos, limit), limit)
    m = JS_IDENT_RE.match(clean, pos)
    if not m or m.group(0) in _JAVA_CONTROL_KEYWORDS:
        return pos
    pos = m.end()
    while pos < limit:
        p = _skip_ws(clean, pos, limit)
        if p < limit and clean[p] == "<":
            pos = _skip_angles(clean, p, limit)
            continue
        if p < limit and clean[p] == ".":
            p2 = _skip_ws(clean, p + 1, limit)
            while p2 < limit and clean[p2] == "@":
                p2 = _skip_ws(clean, _skip_decorator(clean, p2, limit), limit)
            m_seg = JS_IDENT_RE.match(clean, p2)
            if m_seg:
                pos = m_seg.end()
                continue
        if p < limit and clean[p] == "[":
            pos = _skip_balanced(clean, p, "[", "]", limit)
            continue
        break
    return pos


def _advance_past_java_enum_constants(clean: str, start: int, limit: int) -> int:
    pos = start
    while pos < limit:
        ch = clean[pos]
        if ch == ";":
            return pos + 1
        if ch in ("{", "(", "["):
            close_ch = {"{": "}", "(": ")", "[": "]"}[ch]
            pos = _skip_balanced(clean, pos, ch, close_ch, limit)
            continue
        pos += 1
    return limit


def _scan_java_scope(
    clean: str,
    start: int,
    limit: int,
    enclosing_type: str | None,
    lines: _LineTable,
    symbols: dict[str, list[tuple[int, int]]],
) -> None:
    pos = start
    annot_start: int | None = None

    while pos < limit:
        pos = _skip_ws(clean, pos, limit)
        if pos >= limit:
            break
        ch = clean[pos]
        if ch == ";":
            annot_start = None
            pos += 1
            continue
        if ch == "@":
            if _is_java_at_interface(clean, pos, limit) is None:
                if annot_start is None:
                    annot_start = pos
                pos = _skip_decorator(clean, pos, limit)
                continue

        decl_start = annot_start if annot_start is not None else pos
        seen_modifiers: set[str] = set()
        while pos < limit:
            pos = _skip_ws(clean, pos, limit)
            if pos >= limit:
                break
            if clean[pos] == "@" and _is_java_at_interface(clean, pos, limit) is None:
                pos = _skip_decorator(clean, pos, limit)
                continue
            if clean[pos : pos + 10] == "non-sealed" and (
                pos + 10 >= limit or not (clean[pos + 10].isalnum() or clean[pos + 10] == "_")
            ):
                seen_modifiers.add("non-sealed")
                pos += 10
                continue
            m_mod = JS_IDENT_RE.match(clean, pos)
            if m_mod and m_mod.group(0) in _JAVA_MODIFIERS:
                seen_modifiers.add(m_mod.group(0))
                pos = m_mod.end()
                continue
            break

        pos = _skip_ws(clean, pos, limit)
        if pos >= limit:
            break

        if clean[pos] == "{":
            pos = _skip_balanced(clean, pos, "{", "}", limit)
            annot_start = None
            continue

        at_iface_end = (
            _is_java_at_interface(clean, pos, limit) if clean[pos] == "@" else None
        )
        m_kw = None if at_iface_end is not None else JS_IDENT_RE.match(clean, pos)
        kw = "@interface" if at_iface_end is not None else (m_kw.group(0) if m_kw else "")

        if enclosing_type is None and kw in ("package", "import"):
            semi = clean.find(";", pos, limit)
            pos = limit if semi == -1 else semi + 1
            annot_start = None
            continue

        if kw in ("class", "interface", "@interface", "enum", "record"):
            pos = at_iface_end if at_iface_end is not None else m_kw.end()  # type: ignore[union-attr]
            pos = _skip_ws(clean, pos, limit)
            m_tname = JS_IDENT_RE.match(clean, pos)
            t_name = m_tname.group(0) if m_tname else ""
            if m_tname:
                pos = _skip_ws(clean, m_tname.end(), limit)
            if pos < limit and clean[pos] == "<":
                pos = _skip_ws(clean, _skip_angles(clean, pos, limit), limit)
            if kw == "record" and pos < limit and clean[pos] == "(":
                pos = _skip_ws(clean, _skip_balanced(clean, pos, "(", ")", limit), limit)
            while pos < limit and clean[pos] != "{":
                if clean[pos] == "<":
                    pos = _skip_angles(clean, pos, limit)
                elif clean[pos] == "(":
                    pos = _skip_balanced(clean, pos, "(", ")", limit)
                elif clean[pos] == ";":
                    break
                else:
                    pos += 1
            if pos < limit and clean[pos] == "{":
                brace_start = pos
                brace_end = _skip_balanced(clean, brace_start, "{", "}", limit)
                if t_name:
                    span = (lines.line_at(decl_start), lines.line_at(brace_end - 1))
                    _record_symbol(symbols, t_name, span)
                    if enclosing_type:
                        _record_symbol(symbols, f"{enclosing_type}.{t_name}", span)
                inner_start = (
                    _advance_past_java_enum_constants(clean, brace_start + 1, brace_end - 1)
                    if kw == "enum"
                    else brace_start + 1
                )
                if inner_start < brace_end - 1:
                    _scan_java_scope(
                        clean, inner_start, brace_end - 1, t_name or enclosing_type, lines, symbols
                    )
                pos = brace_end
            annot_start = None
            continue

        if enclosing_type is not None:
            if pos < limit and clean[pos] == "<":
                pos = _skip_ws(clean, _skip_angles(clean, pos, limit), limit)

            # Constructor check: `<EnclosingType>(...)` or compact record `<EnclosingType> { ... }`
            m_ctor = JS_IDENT_RE.match(clean, pos)
            if m_ctor and m_ctor.group(0) == enclosing_type:
                after_ctor = _skip_ws(clean, m_ctor.end(), limit)
                if after_ctor < limit and clean[after_ctor] == "(":
                    pos = _skip_balanced(clean, after_ctor, "(", ")", limit)
                    while pos < limit and clean[pos] not in ("{", ";"):
                        pos += 1
                    if pos < limit and clean[pos] == "{":
                        body_end = _skip_balanced(clean, pos, "{", "}", limit)
                        end_offset = body_end - 1
                        pos = body_end
                    elif pos < limit and clean[pos] == ";":
                        end_offset = pos
                        pos += 1
                    else:
                        end_offset = max(decl_start, pos - 1)
                    span = (lines.line_at(decl_start), lines.line_at(end_offset))
                    _record_symbol(symbols, enclosing_type, span)
                    _record_symbol(symbols, f"{enclosing_type}.{enclosing_type}", span)
                    annot_start = None
                    continue
                if after_ctor < limit and clean[after_ctor] == "{":
                    body_end = _skip_balanced(clean, after_ctor, "{", "}", limit)
                    span = (lines.line_at(decl_start), lines.line_at(body_end - 1))
                    _record_symbol(symbols, enclosing_type, span)
                    _record_symbol(symbols, f"{enclosing_type}.{enclosing_type}", span)
                    pos = body_end
                    annot_start = None
                    continue

            after_type = _skip_java_type_ref(clean, pos, limit)
            if after_type > pos:
                pos = _skip_ws(clean, after_type, limit)
                m_mem = JS_IDENT_RE.match(clean, pos)
                if m_mem and m_mem.group(0) not in _JAVA_CONTROL_KEYWORDS:
                    mem_name = m_mem.group(0)
                    pos = _skip_ws(clean, m_mem.end(), limit)
                    if pos < limit and clean[pos] == "(":
                        pos = _skip_balanced(clean, pos, "(", ")", limit)
                        while pos < limit and clean[pos] not in ("{", ";"):
                            if clean[pos] == "[":
                                pos = _skip_balanced(clean, pos, "[", "]", limit)
                            elif clean[pos] == "<":
                                pos = _skip_angles(clean, pos, limit)
                            else:
                                pos += 1
                        if pos < limit and clean[pos] == "{":
                            body_end = _skip_balanced(clean, pos, "{", "}", limit)
                            end_offset = body_end - 1
                            pos = body_end
                        elif pos < limit and clean[pos] == ";":
                            end_offset = pos
                            pos += 1
                        else:
                            end_offset = max(decl_start, pos - 1)
                        span = (lines.line_at(decl_start), lines.line_at(end_offset))
                        _record_symbol(symbols, mem_name, span)
                        _record_symbol(symbols, f"{enclosing_type}.{mem_name}", span)
                        annot_start = None
                        continue

                    # Field / constant declaration
                    field_names = [mem_name]
                    while pos < limit and clean[pos] != ";":
                        if clean[pos] in ("{", "(", "["):
                            close_ch = {"{": "}", "(": ")", "[": "]"}[clean[pos]]
                            pos = _skip_balanced(clean, pos, clean[pos], close_ch, limit)
                            continue
                        if clean[pos] == ",":
                            p_next = _skip_ws(clean, pos + 1, limit)
                            m_f2 = JS_IDENT_RE.match(clean, p_next)
                            if m_f2:
                                field_names.append(m_f2.group(0))
                                pos = m_f2.end()
                                continue
                        pos += 1
                    end_offset = pos if pos < limit else max(decl_start, pos - 1)
                    if pos < limit and clean[pos] == ";":
                        pos += 1
                    is_static_final = {"static", "final"} <= seen_modifiers
                    for fname in field_names:
                        if UPPER_CONST_RE.match(fname) or (is_static_final and fname.isupper()):
                            span = (lines.line_at(decl_start), lines.line_at(end_offset))
                            _record_symbol(symbols, fname, span)
                            _record_symbol(symbols, f"{enclosing_type}.{fname}", span)
                    annot_start = None
                    continue

        if pos < limit:
            if clean[pos] in ("{", "(", "["):
                close_ch = {"{": "}", "(": ")", "[": "]"}[clean[pos]]
                pos = _skip_balanced(clean, pos, clean[pos], close_ch, limit)
            elif m_kw:
                pos = m_kw.end()
            else:
                pos += 1
        annot_start = None


def _index_java(source: str) -> SymbolIndex:
    clean = _sanitize_java(source)
    lines = _LineTable(clean)
    symbols: dict[str, list[tuple[int, int]]] = {}
    _scan_java_scope(clean, 0, len(clean), None, lines, symbols)
    return SymbolIndex(symbols=symbols, parse_error=None)


# ---------------------------------------------------------------------------
# Unified multi-language entrypoint
# ---------------------------------------------------------------------------


def load_file_symbols(
    file_path: Path, cache: dict[Path, SymbolIndex]
) -> SymbolIndex:
    """Index top-level and class/impl/receiver symbols for `file_path` with caching."""
    resolved = file_path.resolve()
    if resolved in cache:
        return cache[resolved]

    suffix = resolved.suffix.lower()
    raw_bytes = resolved.read_bytes()
    if b"\x00" in raw_bytes:
        nul_line = raw_bytes.split(b"\x00", 1)[0].count(b"\n") + 1
        lang_label = "Python source" if suffix == ".py" else "Source"
        err_index = SymbolIndex(
            symbols={},
            parse_error=f"{lang_label} contains NUL byte (line {nul_line})",
        )
        cache[resolved] = err_index
        return err_index

    source = raw_bytes.decode("utf-8", errors="replace")
    if suffix == ".py":
        result = _index_python_source(source, filename=str(resolved))
    elif suffix in _TS_JS_EXTENSIONS:
        result = _index_ts_js(source)
    elif suffix == ".go":
        result = _index_go(source)
    elif suffix == ".rs":
        result = _index_rust(source)
    elif suffix == ".java":
        result = _index_java(source)
    else:
        result = SymbolIndex(symbols={}, parse_error=None)

    cache[resolved] = result
    return result
