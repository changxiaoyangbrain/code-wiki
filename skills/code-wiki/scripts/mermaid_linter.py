"""Zero-dependency static Mermaid syntax analyzer for Code Wiki living docs.

Detects high-frequency Mermaid syntax traps that break GitHub Markdown and
Mermaid.js rendering while maintaining zero false positives across official
Mermaid diagram grammars using only the Python 3.10+ standard library:
1. Unclosed leading YAML frontmatter (`--- ... ---`) and directives (`%%{ ... }%%`).
2. Empty Mermaid blocks, unrecognized diagram headers, and invalid `flowchart` /
   `graph` direction tokens.
3. Unbalanced `subgraph ... end` blocks in `flowchart` / `graph` and structural
   `alt` / `opt` / `loop` / `par` / `critical` / `break` / `rect` / `box` ... `end`
   blocks in `sequenceDiagram`.
4. Unquoted special characters (`(`, `)`, `[`, `]`, `{`, `}`) and unclosed quotes
   or shape delimiters inside `flowchart` / `graph` node shape definitions.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

__all__ = [
    "MermaidIssue",
    "SUPPORTED_MERMAID_DIAGRAM_TYPES",
    "VALID_FLOWCHART_DIRECTIONS",
    "lint_mermaid_lines",
]


@dataclass(frozen=True)
class MermaidIssue:
    line: int
    message: str


SUPPORTED_MERMAID_DIAGRAM_TYPES: tuple[str, ...] = (
    "flowchart",
    "graph",
    "sequenceDiagram",
    "classDiagram",
    "stateDiagram",
    "stateDiagram-v2",
    "erDiagram",
    "gantt",
    "pie",
    "gitGraph",
    "journey",
    "mindmap",
    "timeline",
    "quadrantChart",
    "xychart-beta",
    "sankey-beta",
    "block-beta",
    "packet-beta",
    "kanban",
    "architecture-beta",
    "requirementDiagram",
    "zenuml",
    "C4Context",
    "C4Container",
    "C4Component",
    "C4Dynamic",
    "C4Deployment",
    "classDiagram-v2",
    "xychart",
    "sankey",
    "block",
    "packet",
    "architecture",
)

VALID_FLOWCHART_DIRECTIONS: tuple[str, ...] = ("TB", "TD", "BT", "RL", "LR")

_SUPPORTED_DIAGRAM_SET: frozenset[str] = frozenset(SUPPORTED_MERMAID_DIAGRAM_TYPES)
_VALID_DIRECTIONS_SET: frozenset[str] = frozenset(VALID_FLOWCHART_DIRECTIONS)

_FLOWCHART_SKIP_STMT_RE = re.compile(
    r"^(classDef|class|style|linkStyle|click|direction)(?:\s+(.*))?$"
)

# Flowchart link/arrow operators (with optional v11 edge ID prefix `edgeId@`).
_FLOWCHART_ARROW_RE = re.compile(
    r"(?:[A-Za-z0-9_][A-Za-z0-9_.-]*@)?"
    r"(?:"
    r"<--+>"
    r"|<-\.+-+>"
    r"|<-\.+>"
    r"|<==+>"
    r"|o--+o(?![A-Za-z0-9_])"
    r"|x--+x(?![A-Za-z0-9_])"
    r"|-\.+-+(?:>|[ox](?![A-Za-z0-9_]))?"
    r"|-\.+>"
    r"|==+(?:>|[ox](?![A-Za-z0-9_]))"
    r"|===+"
    r"|~~~+"
    r"|--+(?:>|[ox](?![A-Za-z0-9_]))"
    r"|---+"
    r")"
)

_STARTS_WITH_FLOWCHART_ARROW_RE = re.compile(
    r"^(?:<--+|--+|-\.|==+|~~~+|o--+o\b|x--+x\b)"
)

_INLINE_DASH_TAIL_RE = re.compile(
    r"--+(?:>|[ox](?![A-Za-z0-9_]))|---+"
)
_INLINE_DOT_TAIL_RE = re.compile(
    r"-?\.+-+(?:>|[ox](?![A-Za-z0-9_]))|-\.-+"
)
_INLINE_THICK_TAIL_RE = re.compile(
    r"==+(?:>|[ox](?![A-Za-z0-9_]))|===+"
)

# Longest-Match-First node shape delimiter pairs (excluding `@{` metadata syntax,
# which uses a dedicated balanced-brace scanner).
_NODE_SHAPE_SPECS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("(((", (")))",)),
    ("((", ("))",)),
    ("([", ("])",)),
    ("[[", ("]]",)),
    ("[(", (")]",)),
    ("{{", ("}}",)),
    ("[/", ("/]", "\\]")),
    ("[\\", ("\\]", "/]")),
    (">", ("]",)),
    ("[", ("]",)),
    ("(", (")",)),
    ("{", ("}",)),
)

_SEQ_BLOCK_OPENERS: tuple[str, ...] = (
    "alt",
    "opt",
    "loop",
    "par",
    "critical",
    "break",
    "rect",
    "box",
)
_SEQ_ARROW_PREFIX_RE = re.compile(r"^(?:<<)?--?(?:>>|>|x|\))")

_UNQUOTED_SPECIAL_CHARS: frozenset[str] = frozenset("()[]{}")
_NODE_ID_BLOCKED_PREV: frozenset[str] = frozenset("-=</.@#")


def _preprocess_mermaid_lines(
    lines: Sequence[str], *, start_line: int
) -> tuple[list[tuple[int, str]], list[MermaidIssue], bool]:
    """Strip frontmatter, `%%{...}%%` directives, and `%%` line comments.

    Returns `(cleaned_lines, issues, should_abort)`.
    """
    if not lines:
        return [], [MermaidIssue(start_line, "Empty Mermaid diagram block")], True

    first_non_blank: int | None = None
    for idx, raw in enumerate(lines):
        if raw.strip():
            first_non_blank = idx
            break

    if first_non_blank is None:
        return [], [MermaidIssue(start_line, "Empty Mermaid diagram block")], True

    scan_start = first_non_blank
    if lines[first_non_blank].strip() == "---":
        fm_open_line = start_line + first_non_blank
        fm_close_idx: int | None = None
        for idx in range(first_non_blank + 1, len(lines)):
            if lines[idx].strip() == "---":
                fm_close_idx = idx
                break
        if fm_close_idx is None:
            return (
                [],
                [
                    MermaidIssue(
                        fm_open_line,
                        "Unclosed Mermaid YAML frontmatter ('---')",
                    )
                ],
                True,
            )
        scan_start = fm_close_idx + 1

    cleaned_lines: list[tuple[int, str]] = []
    issues: list[MermaidIssue] = []
    in_directive = False
    directive_open_line = 0

    for idx in range(scan_start, len(lines)):
        raw_line = lines[idx]
        lineno = start_line + idx
        out_chars: list[str] = []
        i = 0
        n = len(raw_line)
        in_double_quote = False
        paren_depth = 0
        bracket_depth = 0
        brace_depth = 0

        while i < n:
            if in_directive:
                close_pos = raw_line.find("}%%", i)
                if close_pos == -1:
                    i = n
                else:
                    in_directive = False
                    i = close_pos + 3
                    if out_chars and not out_chars[-1].isspace():
                        out_chars.append(" ")
                continue

            ch = raw_line[i]
            if in_double_quote:
                out_chars.append(ch)
                if ch == "\\" and i + 1 < n:
                    out_chars.append(raw_line[i + 1])
                    i += 2
                    continue
                if ch == '"':
                    in_double_quote = False
                i += 1
                continue

            if ch == '"':
                in_double_quote = True
                out_chars.append(ch)
                i += 1
                continue

            if (
                paren_depth == 0
                and bracket_depth == 0
                and brace_depth == 0
            ):
                if raw_line.startswith("%%{", i):
                    in_directive = True
                    directive_open_line = lineno
                    i += 3
                    continue

                if raw_line.startswith("%%", i):
                    break

            if ch == "(":
                paren_depth += 1
            elif ch == ")" and paren_depth > 0:
                paren_depth -= 1
            elif ch == "[":
                bracket_depth += 1
            elif ch == "]" and bracket_depth > 0:
                bracket_depth -= 1
            elif ch == "{":
                brace_depth += 1
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1

            out_chars.append(ch)
            i += 1

        cleaned = "".join(out_chars)
        if cleaned.strip():
            cleaned_lines.append((lineno, cleaned))

    if in_directive:
        issues.append(
            MermaidIssue(
                directive_open_line,
                "Unclosed Mermaid directive ('%%{ ... }%%')",
            )
        )
        if not cleaned_lines:
            return cleaned_lines, issues, True

    if not cleaned_lines:
        return [], [MermaidIssue(start_line, "Empty Mermaid diagram block")], True

    return cleaned_lines, issues, False


def _split_flowchart_statements(line_text: str) -> list[str]:
    """Split a flowchart line on top-level `;` outside quotes, shapes, ribbons, and pipes."""
    stmts: list[str] = []
    start = 0
    in_double_quote = False
    in_pipe = False
    in_ribbon = False
    paren_depth = 0
    bracket_depth = 0
    brace_depth = 0
    i = 0
    n = len(line_text)

    while i < n:
        ch = line_text[i]
        if in_double_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_double_quote = False
            i += 1
            continue

        if ch == '"':
            in_double_quote = True
            i += 1
            continue

        if (
            paren_depth == 0
            and bracket_depth == 0
            and brace_depth == 0
            and not in_ribbon
        ):
            if ch == "|":
                in_pipe = not in_pipe
                i += 1
                continue
            if not in_pipe and ch == ";":
                stmts.append(line_text[start:i])
                start = i + 1
                i += 1
                continue
            if (
                not in_pipe
                and ch == ">"
                and i > 0
                and (line_text[i - 1].isalnum() or line_text[i - 1] == "_")
            ):
                in_ribbon = True
                i += 1
                continue

        if not in_pipe:
            if ch == "(":
                paren_depth += 1
            elif ch == ")" and paren_depth > 0:
                paren_depth -= 1
            elif ch == "[":
                bracket_depth += 1
            elif ch == "]":
                if bracket_depth > 0:
                    bracket_depth -= 1
                elif in_ribbon:
                    in_ribbon = False
            elif ch == "{":
                brace_depth += 1
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1

        i += 1

    stmts.append(line_text[start:])
    return stmts


def _split_first_top_level_semicolon(text: str) -> tuple[str, bool, str]:
    parts = _split_flowchart_statements(text)
    if len(parts) <= 1:
        return text, False, ""
    first = parts[0]
    rest = text[len(first) + 1 :]
    return first, True, rest


def _skip_hspace(text: str, pos: int) -> int:
    n = len(text)
    while pos < n and text[pos] in (" ", "\t"):
        pos += 1
    return pos


def _find_unescaped_quote(text: str, start: int, quote_char: str) -> int:
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch == quote_char:
            return i
        i += 1
    return -1


def _match_closer_at(
    text: str, pos: int, valid_closers: tuple[str, ...]
) -> str | None:
    for closer in valid_closers:
        if text.startswith(closer, pos):
            return closer
    return None


def _consume_inline_edge_label(
    stmt: str, start_pos: int, kind: str
) -> int | None:
    """If `start_pos` begins an inline link label (`-- text -->`), return end index."""
    n = len(stmt)
    after_open = start_pos + 2
    if after_open >= n or not (
        stmt[after_open].isspace() or stmt[after_open] == '"'
    ):
        return None

    if kind == "--":
        tail_re = _INLINE_DASH_TAIL_RE
    elif kind == "-.":
        tail_re = _INLINE_DOT_TAIL_RE
    else:
        tail_re = _INLINE_THICK_TAIL_RE

    i = after_open
    in_double_quote = False
    while i < n:
        ch = stmt[i]
        if in_double_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_double_quote = False
            i += 1
            continue
        if ch == '"':
            in_double_quote = True
            i += 1
            continue
        m = tail_re.match(stmt, i)
        if m is not None:
            return m.end()
        i += 1
    return None


def _scan_node_id(stmt: str, pos: int) -> tuple[str, int] | None:
    """Scan a flowchart node identifier starting at `pos` without eating arrow stems."""
    n = len(stmt)
    if pos >= n:
        return None
    first = stmt[pos]
    if not (first.isalnum() or first == "_"):
        return None
    if pos > 0 and stmt[pos - 1] in _NODE_ID_BLOCKED_PREV:
        return None

    j = pos + 1
    while j < n:
        ch = stmt[j]
        if ch.isalnum() or ch == "_":
            j += 1
            continue
        if ch in ("-", "."):
            # Stop before `--`, `-.`, `..`, or trailing `-` / `.` not followed by ident char
            if j + 1 >= n:
                break
            nxt = stmt[j + 1]
            if not (nxt.isalnum() or nxt == "_"):
                break
            j += 1
            continue
        break

    return stmt[pos:j], j


def _consume_multiline_metadata_block(
    stmt: str,
    content_start: int,
    body_lines: Sequence[tuple[int, str]],
    current_line_idx: int,
) -> tuple[int, str] | None:
    """Consume balanced `{ ... }` for `id@{ ... }`, returning `(line_idx, remaining_tail)`."""
    depth = 1
    in_quote: str | None = None

    def _scan_chunk(chunk: str, start_idx: int) -> int | None:
        nonlocal depth, in_quote
        k = start_idx
        length = len(chunk)
        while k < length:
            ch = chunk[k]
            if in_quote is not None:
                if ch == "\\" and k + 1 < length:
                    k += 2
                    continue
                if ch == in_quote:
                    in_quote = None
                k += 1
                continue
            if ch in ('"', "'"):
                in_quote = ch
                k += 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return k + 1
            k += 1
        return None

    end_col = _scan_chunk(stmt, content_start)
    if end_col is not None:
        return current_line_idx, stmt[end_col:]

    for next_idx in range(current_line_idx + 1, len(body_lines)):
        next_text = body_lines[next_idx][1]
        end_col = _scan_chunk(next_text, 0)
        if end_col is not None:
            return next_idx, next_text[end_col:]

    return None


def _consume_multiline_double_quoted_shape(
    body_lines: Sequence[tuple[int, str]],
    current_line_idx: int,
    valid_closers: tuple[str, ...],
) -> tuple[int, str] | None:
    """Look ahead across subsequent lines for the closing `"` + `closer` of a multi-line label."""
    for next_idx in range(current_line_idx + 1, len(body_lines)):
        next_text = body_lines[next_idx][1]
        q_end = _find_unescaped_quote(next_text, 0, '"')
        if q_end == -1:
            # If an unquoted closer + arrow or new statement starts without closing quote,
            # continue scanning until the first quote or EOF decides validity.
            continue
        after_q = _skip_hspace(next_text, q_end + 1)
        matched_closer = _match_closer_at(next_text, after_q, valid_closers)
        if matched_closer is not None:
            after_closer = after_q + len(matched_closer)
            if after_closer < len(next_text) and next_text[after_closer] == '"':
                return None
            return next_idx, next_text[after_closer:]
        return None
    return None


def _format_unquoted_special_msg(node_id: str) -> str:
    return (
        f"Unquoted special character in flowchart node {node_id!r} label; "
        f'wrap the label in double quotes, e.g. {node_id}["..."]'
    )


def _validate_shape_delimiter_content(
    *,
    stmt: str,
    node_id: str,
    after_id: int,
    matched_open: str,
    valid_closers: tuple[str, ...],
    lineno: int,
    line_idx: int,
    stmt_idx: int,
    pending_stmts: Sequence[str],
    body_lines: Sequence[tuple[int, str]],
    issues: list[MermaidIssue],
) -> tuple[int, tuple[int, str] | None]:
    """Validate `node_id` + `matched_open` ... `valid_closers` shape syntax."""
    n = len(stmt)
    content_start = after_id + len(matched_open)
    inner_pos = _skip_hspace(stmt, content_start)

    # Subcase A1: Double-quoted node label `id["..."]`
    if inner_pos < n and stmt[inner_pos] == '"':
        q_end = _find_unescaped_quote(stmt, inner_pos + 1, '"')
        if q_end != -1:
            after_q = _skip_hspace(stmt, q_end + 1)
            matched_closer = _match_closer_at(stmt, after_q, valid_closers)
            if matched_closer is not None:
                return after_q + len(matched_closer), None
            if after_q >= n:
                issues.append(
                    MermaidIssue(
                        lineno,
                        f"Unclosed shape delimiter {valid_closers[0]!r} on flowchart node {node_id!r}",
                    )
                )
                return n, None
            earlier_closers = [
                (stmt.find(c, inner_pos + 1, q_end), c)
                for c in valid_closers
                if stmt.find(c, inner_pos + 1, q_end) != -1
            ]
            if earlier_closers:
                first_c_pos, first_c = min(
                    earlier_closers, key=lambda item: item[0]
                )
                issues.append(
                    MermaidIssue(
                        lineno,
                        f"Unclosed quote in flowchart node {node_id!r} label",
                    )
                )
                return first_c_pos + len(first_c), None
            issues.append(
                MermaidIssue(
                    lineno,
                    f"Unclosed shape delimiter {valid_closers[0]!r} on flowchart node {node_id!r}",
                )
            )
            later_closers = [
                (stmt.find(c, after_q), c)
                for c in valid_closers
                if stmt.find(c, after_q) != -1
            ]
            if later_closers:
                lc_pos, lc = min(later_closers, key=lambda item: item[0])
                return lc_pos + len(lc), None
            return n, None

        ml_res = (
            _consume_multiline_double_quoted_shape(
                body_lines, line_idx, valid_closers
            )
            if stmt_idx == len(pending_stmts)
            and not any(
                stmt.find(c, inner_pos + 1) != -1 for c in valid_closers
            )
            else None
        )
        if ml_res is not None:
            return n, ml_res
        issues.append(
            MermaidIssue(
                lineno,
                f"Unclosed quote in flowchart node {node_id!r} label",
            )
        )
        return n, None

    # Subcase A2: Single-quoted node label `id['...']`
    if inner_pos < n and stmt[inner_pos] == "'":
        q_end = _find_unescaped_quote(stmt, inner_pos + 1, "'")
        if q_end != -1:
            after_q = _skip_hspace(stmt, q_end + 1)
            matched_closer = _match_closer_at(stmt, after_q, valid_closers)
            if matched_closer is not None:
                inner_slice = stmt[inner_pos + 1 : q_end]
                if any(c in _UNQUOTED_SPECIAL_CHARS for c in inner_slice):
                    issues.append(
                        MermaidIssue(
                            lineno,
                            _format_unquoted_special_msg(node_id),
                        )
                    )
                return after_q + len(matched_closer), None
        issues.append(
            MermaidIssue(
                lineno,
                f"Unclosed quote in flowchart node {node_id!r} label",
            )
        )
        return n, None

    # Subcase B: Unquoted node label
    k = content_start
    inner_paren = 0
    inner_bracket = 0
    inner_brace = 0
    has_special = False
    closed_at: int | None = None

    while k < n:
        candidate_closer = _match_closer_at(stmt, k, valid_closers)
        if candidate_closer is not None:
            lead = candidate_closer[0]
            blocked = (
                (lead == ")" and inner_paren > 0)
                or (lead in ("]", "/", "\\") and inner_bracket > 0)
                or (lead == "}" and inner_brace > 0)
            )
            if not blocked:
                closed_at = k + len(candidate_closer)
                break

        cur = stmt[k]
        if cur == "(":
            has_special = True
            inner_paren += 1
        elif cur == ")":
            has_special = True
            if inner_paren > 0:
                inner_paren -= 1
        elif cur == "[":
            has_special = True
            inner_bracket += 1
        elif cur == "]":
            has_special = True
            if inner_bracket > 0:
                inner_bracket -= 1
        elif cur == "{":
            has_special = True
            inner_brace += 1
        elif cur == "}":
            has_special = True
            if inner_brace > 0:
                inner_brace -= 1
        k += 1

    if closed_at is None:
        issues.append(
            MermaidIssue(
                lineno,
                f"Unclosed shape delimiter {valid_closers[0]!r} on flowchart node {node_id!r}",
            )
        )
        return n, None

    if has_special:
        issues.append(
            MermaidIssue(
                lineno,
                _format_unquoted_special_msg(node_id),
            )
        )
    return closed_at, None


def _lint_flowchart_body(
    body_lines: Sequence[tuple[int, str]], issues: list[MermaidIssue]
) -> None:
    subgraph_stack: list[int] = []
    total_lines = len(body_lines)
    if total_lines == 0:
        return

    line_idx = 0
    pending_stmts = _split_flowchart_statements(body_lines[0][1])
    stmt_idx = 0

    while line_idx < total_lines:
        lineno = body_lines[line_idx][0]
        if stmt_idx >= len(pending_stmts):
            line_idx += 1
            if line_idx < total_lines:
                pending_stmts = _split_flowchart_statements(body_lines[line_idx][1])
                stmt_idx = 0
            continue

        stmt = pending_stmts[stmt_idx]
        stmt_idx += 1
        stripped = stmt.strip()
        if not stripped:
            continue

        if stripped == "end":
            if subgraph_stack:
                subgraph_stack.pop()
            else:
                issues.append(
                    MermaidIssue(lineno, "Stray 'end' without matching 'subgraph'")
                )
            continue

        if stripped == "subgraph" or (
            stripped.startswith("subgraph")
            and stripped[8].isspace()
            and not _STARTS_WITH_FLOWCHART_ARROW_RE.match(stripped[8:].lstrip())
        ):
            subgraph_stack.append(lineno)
            rest = stripped[8:].lstrip()
            if rest:
                sg_scan = _scan_node_id(rest, 0)
                if sg_scan is not None:
                    sg_id, after_sg_id = sg_scan
                    if after_sg_id < len(rest) and rest[after_sg_id] == "[":
                        _, ml_jump = _validate_shape_delimiter_content(
                            stmt=rest,
                            node_id=sg_id,
                            after_id=after_sg_id,
                            matched_open="[",
                            valid_closers=("]",),
                            lineno=lineno,
                            line_idx=line_idx,
                            stmt_idx=stmt_idx,
                            pending_stmts=pending_stmts,
                            body_lines=body_lines,
                            issues=issues,
                        )
                        if ml_jump is not None:
                            next_line_idx, remaining_tail = ml_jump
                            line_idx = next_line_idx
                            pending_stmts = _split_flowchart_statements(
                                remaining_tail
                            )
                            stmt_idx = 0
            continue

        skip_match = _FLOWCHART_SKIP_STMT_RE.match(stripped)
        if skip_match is not None:
            rest_after_kw = (skip_match.group(2) or "").lstrip()
            if not rest_after_kw or not _STARTS_WITH_FLOWCHART_ARROW_RE.match(
                rest_after_kw
            ):
                continue

        pos = 0
        n = len(stmt)
        jumped_multiline = False

        while pos < n:
            ch = stmt[pos]
            if ch.isspace() or ch == "&":
                pos += 1
                continue

            if stmt.startswith(":::", pos):
                pos += 3
                while pos < n and (
                    stmt[pos].isalnum() or stmt[pos] in ("_", "-")
                ):
                    pos += 1
                continue

            # Check inline edge labels (`-- text -->`, `-. text .->`, `== text ==>`)
            if (
                stmt.startswith("--", pos)
                and not stmt.startswith("---", pos)
                and not stmt.startswith("-->", pos)
                and not (
                    pos + 2 < n
                    and stmt[pos + 2] in ("o", "x")
                    and (pos + 3 >= n or not (stmt[pos + 3].isalnum() or stmt[pos + 3] == "_"))
                )
            ):
                inline_end = _consume_inline_edge_label(stmt, pos, "--")
                if inline_end is not None:
                    pos = inline_end
                    continue

            if stmt.startswith("-.", pos) and not stmt.startswith("-.-", pos) and not stmt.startswith("-.->", pos):
                inline_end = _consume_inline_edge_label(stmt, pos, "-.")
                if inline_end is not None:
                    pos = inline_end
                    continue

            if (
                stmt.startswith("==", pos)
                and not stmt.startswith("===", pos)
                and not stmt.startswith("==>", pos)
            ):
                inline_end = _consume_inline_edge_label(stmt, pos, "==")
                if inline_end is not None:
                    pos = inline_end
                    continue

            # Standard flowchart link/arrow operators (and optional trailing `|...|` edge label)
            arrow_match = _FLOWCHART_ARROW_RE.match(stmt, pos)
            if arrow_match is not None:
                pos = _skip_hspace(stmt, arrow_match.end())
                if pos < n and stmt[pos] == "|":
                    p = pos + 1
                    p_trimmed = _skip_hspace(stmt, p)
                    if p_trimmed < n and stmt[p_trimmed] == '"':
                        q_close = _find_unescaped_quote(stmt, p_trimmed + 1, '"')
                        after_q = _skip_hspace(stmt, q_close + 1) if q_close != -1 else -1
                        if q_close != -1 and after_q < n and stmt[after_q] == "|":
                            pos = after_q + 1
                            continue
                    pipe_close = stmt.find("|", p)
                    if pipe_close != -1:
                        pos = pipe_close + 1
                    else:
                        issues.append(
                            MermaidIssue(
                                lineno,
                                "Unclosed edge label pipe ('|...|') in flowchart",
                            )
                        )
                        pos = n
                continue

            if ch == '"':
                q_end = _find_unescaped_quote(stmt, pos + 1, '"')
                pos = (q_end + 1) if q_end != -1 else n
                continue

            node_scan = _scan_node_id(stmt, pos)
            if node_scan is not None:
                node_id, after_id = node_scan
                if after_id >= n:
                    pos = after_id
                    continue

                if stmt.startswith("@{", after_id):
                    meta_res = _consume_multiline_metadata_block(
                        stmt, after_id + 2, body_lines, line_idx
                    )
                    if meta_res is None:
                        issues.append(
                            MermaidIssue(
                                lineno,
                                f"Unclosed '@{{...}}' metadata block on flowchart node {node_id!r}",
                            )
                        )
                        pos = n
                    else:
                        next_line_idx, remaining_tail = meta_res
                        if next_line_idx == line_idx:
                            stmt = remaining_tail
                            n = len(stmt)
                            pos = 0
                        else:
                            line_idx = next_line_idx
                            pending_stmts = _split_flowchart_statements(
                                remaining_tail
                            )
                            stmt_idx = 0
                            jumped_multiline = True
                            break
                    continue

                matched_open: str | None = None
                valid_closers: tuple[str, ...] = ()
                for open_delim, closers in _NODE_SHAPE_SPECS:
                    if stmt.startswith(open_delim, after_id):
                        matched_open = open_delim
                        valid_closers = closers
                        break

                if matched_open is None:
                    pos = after_id
                    continue

                pos, ml_jump = _validate_shape_delimiter_content(
                    stmt=stmt,
                    node_id=node_id,
                    after_id=after_id,
                    matched_open=matched_open,
                    valid_closers=valid_closers,
                    lineno=lineno,
                    line_idx=line_idx,
                    stmt_idx=stmt_idx,
                    pending_stmts=pending_stmts,
                    body_lines=body_lines,
                    issues=issues,
                )
                if ml_jump is not None:
                    next_line_idx, remaining_tail = ml_jump
                    line_idx = next_line_idx
                    pending_stmts = _split_flowchart_statements(remaining_tail)
                    stmt_idx = 0
                    jumped_multiline = True
                    break
                continue

            pos += 1

        if jumped_multiline:
            continue

    for open_line in subgraph_stack:
        issues.append(
            MermaidIssue(
                open_line,
                "Unclosed 'subgraph' block (missing matching 'end')",
            )
        )


def _lint_sequence_body(
    body_lines: Sequence[tuple[int, str]], issues: list[MermaidIssue]
) -> None:
    block_stack: list[tuple[str, int]] = []

    for lineno, raw_line in body_lines:
        cleaned = raw_line.strip().rstrip(";").strip()
        if not cleaned:
            continue

        if cleaned == "end":
            if block_stack:
                block_stack.pop()
            else:
                issues.append(
                    MermaidIssue(
                        lineno,
                        "Stray 'end' without matching block opener in sequenceDiagram",
                    )
                )
            continue

        for kw in _SEQ_BLOCK_OPENERS:
            if cleaned == kw or (
                cleaned.startswith(kw) and cleaned[len(kw)].isspace()
            ):
                rest = cleaned[len(kw) :].lstrip()
                if not rest or not _SEQ_ARROW_PREFIX_RE.match(rest):
                    block_stack.append((kw, lineno))
                break

    for kw, open_line in block_stack:
        issues.append(
            MermaidIssue(
                open_line,
                f"Unclosed {kw!r} block in sequenceDiagram (missing matching 'end')",
            )
        )


def lint_mermaid_lines(
    lines: Sequence[str], *, start_line: int = 1
) -> list[MermaidIssue]:
    """Statically analyze Mermaid diagram lines and return syntax issues."""
    cleaned_lines, issues, should_abort = _preprocess_mermaid_lines(
        lines, start_line=start_line
    )
    if should_abort:
        return issues

    header_line, header_raw = cleaned_lines[0]
    header_clause, has_semi, after_semi = _split_first_top_level_semicolon(
        header_raw
    )
    tokens = header_clause.strip().split()
    if not tokens:
        first_token = header_raw.strip().split()[0]
        issues.append(
            MermaidIssue(
                header_line,
                f"Unrecognized Mermaid diagram type {first_token!r}",
            )
        )
        issues.sort(key=lambda item: item.line)
        return issues

    raw_first = tokens[0]
    if raw_first in _SUPPORTED_DIAGRAM_SET:
        diagram_type = raw_first
    elif (
        raw_first.endswith(":")
        and raw_first[:-1] in _SUPPORTED_DIAGRAM_SET
    ):
        diagram_type = raw_first[:-1]
    else:
        issues.append(
            MermaidIssue(
                header_line,
                f"Unrecognized Mermaid diagram type {raw_first!r}",
            )
        )
        issues.sort(key=lambda item: item.line)
        return issues

    extra_header_stmt = ""
    if diagram_type in ("flowchart", "graph") and len(tokens) >= 2:
        dir_token = tokens[1]
        if dir_token not in _VALID_DIRECTIONS_SET:
            issues.append(
                MermaidIssue(
                    header_line,
                    f"Invalid flowchart/graph direction {dir_token!r} (expected TB, TD, BT, RL, or LR)",
                )
            )
        elif len(tokens) > 2:
            extra_header_stmt = " ".join(tokens[2:])

    body_lines: list[tuple[int, str]] = []
    if extra_header_stmt:
        body_lines.append((header_line, extra_header_stmt))
    if has_semi and after_semi.strip():
        body_lines.append((header_line, after_semi))
    body_lines.extend(cleaned_lines[1:])

    if diagram_type in ("flowchart", "graph"):
        _lint_flowchart_body(body_lines, issues)
    elif diagram_type == "sequenceDiagram":
        _lint_sequence_body(body_lines, issues)

    issues.sort(key=lambda item: item.line)
    return issues
