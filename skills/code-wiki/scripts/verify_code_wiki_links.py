#!/usr/bin/env python3
"""Zero-dependency Code Wiki living documentation, AST symbol, and drift validator.

Validates managed Markdown architecture/flow pages, standalone Mermaid (.mmd)
files, and Codemap (.json) traces using only the Python 3.10+ standard library:
1. Blocks developer-machine absolute paths (/Volumes/, /Users/, /home/<user>/, C:\\Users\\)
   and optional project-configured `forbidden_patterns` from `.code-wiki.json`.
2. Enforces commit-baseline headers (Chinese or English) and closed ```mermaid
   diagrams on core Code Wiki pages, plus fail-closed fence matching.
3. Verifies every Markdown relative link resolves inside `repo_root` to an
   existing regular file (not a bare directory) with valid `#L<start>[-L<end>]`
   line bounds, supporting Next.js `[id]` / `(group)` paths and escaped brackets.
4. Verifies Codemap `.json` schemas, repo-relative `locations[].path`,
   `lineNumber` bounds, and optional `locations[].symbol` bindings.
5. Parses target `.py` files with Python `ast` to detect shifted functions,
   classes, methods (`ClassName.method`), and module constants via both explicit
   `"symbol:..."` link titles and implicit `[label]` / backtick context checks.
6. Emits graded `source-drift` warnings (with GitHub Actions `::warning`
   annotations, exit 0 by default; exit 1 with `--fail-on-drift`) when referenced
   source files change relative to a core page's recorded baseline commit SHA.
"""

from __future__ import annotations

import argparse
import ast
import glob as glob_mod
import json
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

MACHINE_PATH_RE = re.compile(
    r"(/Volumes/|/Users/|/home/[A-Za-z0-9_.-]+/|[A-Za-z]:[\\/]Users[\\/])"
)
BASELINE_RE = re.compile(
    r"(?:Code Wiki 基线.*?`([0-9a-f]{7,40})`.*?(?:更新日期|日期)[：:]\s*`(\d{4}-\d{2}-\d{2})`"
    r"|Code Wiki Baseline.*?`([0-9a-f]{7,40})`.*?(?:Updated|Date)[：:]\s*`(\d{4}-\d{2}-\d{2})`)",
    re.IGNORECASE,
)
NUMBERED_FLOW_RE = re.compile(r"^\d{2}-.*\.md$")
FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")
INLINE_CODE_RE = re.compile(r"(?<!`)(`+)(.+?)(?<!`)\1(?!`)")
LINE_ANCHOR_RE = re.compile(r"^L(\d+)(?:-L?(\d+))?$")
UPPER_CONST_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,}$")
EXPLICIT_SYMBOL_TITLE_RE = re.compile(r"^symbols?:(.*)$")
LIST_ITEM_RE = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+")
IDENT_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*")
LINE_NUMBER_TOKEN_RE = re.compile(r"^L\d+$")
FILE_NAME_IN_CODE_RE = re.compile(
    r"\b[A-Za-z0-9_.-]+\.(?:py|tsx?|jsx?|json|mmd|md|sh|ya?ml|go|rs|java)\b"
)
GLOB_META_RE = re.compile(r"[*?\[\]]")
IGNORED_SCHEMES = ("http://", "https://", "mailto:", "tel:", "data:", "javascript:")
SUPPORTED_SUFFIXES = {".md", ".json", ".mmd"}
DEFAULT_CONFIG_FILENAME = ".code-wiki.json"


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    rule: str
    message: str


@dataclass(frozen=True)
class LinkSpec:
    label: str
    destination: str
    title: str | None = None


@dataclass(frozen=True)
class ForbiddenPattern:
    regex: re.Pattern[str]
    message: str


@dataclass(frozen=True)
class WikiConfig:
    targets: list[Path] = field(default_factory=list)
    core_resolved: frozenset[Path] = field(default_factory=frozenset)
    forbidden_patterns: tuple[ForbiddenPattern, ...] = ()
    has_config_file: bool = False


@dataclass(frozen=True)
class _PythonSymbolIndex:
    symbols: dict[str, list[tuple[int, int]]]
    parse_error: str | None = None


def _display_path(repo_root: Path, file_path: Path) -> str:
    try:
        return file_path.resolve().relative_to(repo_root.resolve()).as_posix()
    except ValueError:
        return file_path.as_posix()


def _is_inside_repo(repo_root: Path, target_path: Path) -> bool:
    try:
        target_path.resolve().relative_to(repo_root.resolve())
        return True
    except ValueError:
        return False


def _expand_config_entries(
    repo_root: Path, entries: Sequence[str], *, config_rel: str
) -> tuple[list[Path], list[Violation]]:
    expanded: list[Path] = []
    errors: list[Violation] = []
    for item in entries:
        rel_pattern = item.strip()
        if not rel_pattern or Path(rel_pattern).is_absolute():
            errors.append(
                Violation(
                    config_rel,
                    1,
                    "config-schema",
                    f"Config path entry must be a non-empty repo-relative string: {item!r}",
                )
            )
            continue
        literal_candidate = repo_root / rel_pattern
        if not _is_inside_repo(repo_root, literal_candidate):
            errors.append(
                Violation(
                    config_rel,
                    1,
                    "config-schema",
                    f"Configured path escapes repository root: {rel_pattern!r}",
                )
            )
            continue
        if literal_candidate.is_file() or not GLOB_META_RE.search(rel_pattern):
            # Keep literal entries unconditionally so missing required files fail closed
            expanded.append(literal_candidate)
        else:
            matches = sorted(
                repo_root / p
                for p in glob_mod.glob(
                    rel_pattern, root_dir=repo_root, recursive=True
                )
            )
            for match in matches:
                if not _is_inside_repo(repo_root, match):
                    errors.append(
                        Violation(
                            config_rel,
                            1,
                            "config-schema",
                            f"Glob match escapes repository root: {rel_pattern!r}",
                        )
                    )
                elif match.is_file():
                    expanded.append(match)
    return expanded, errors


def load_wiki_config(
    repo_root: Path, config_path: Path | None = None
) -> tuple[WikiConfig, list[Violation]]:
    """Load `.code-wiki.json` if present, or auto-discover conventional paths."""

    root = repo_root.resolve()
    cfg_file = (
        (config_path if config_path.is_absolute() else (root / config_path))
        if config_path is not None
        else (root / DEFAULT_CONFIG_FILENAME)
    )
    cfg_rel = _display_path(root, cfg_file)

    if config_path is not None and not cfg_file.is_file():
        return WikiConfig(), [
            Violation(cfg_rel, 1, "config-schema", f"Config file not found: {cfg_rel}")
        ]

    if cfg_file.is_file():
        try:
            raw = json.loads(cfg_file.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return WikiConfig(), [
                Violation(
                    cfg_rel,
                    exc.lineno,
                    "config-schema",
                    f"Invalid JSON in {cfg_rel}: {exc.msg}",
                )
            ]
        if not isinstance(raw, dict):
            return WikiConfig(), [
                Violation(
                    cfg_rel,
                    1,
                    "config-schema",
                    f"{cfg_rel} root must be a JSON object",
                )
            ]

        allowed_keys = {"core_pages", "support_files", "forbidden_patterns"}
        unknown = sorted(set(raw.keys()) - allowed_keys)
        if unknown:
            return WikiConfig(), [
                Violation(
                    cfg_rel,
                    1,
                    "config-schema",
                    f"Unknown keys in {cfg_rel}: {', '.join(unknown)}",
                )
            ]

        core_entries = raw.get("core_pages", [])
        support_entries = raw.get("support_files", [])
        raw_forbidden = raw.get("forbidden_patterns", [])
        if (
            not isinstance(core_entries, list)
            or not all(isinstance(x, str) for x in core_entries)
            or not isinstance(support_entries, list)
            or not all(isinstance(x, str) for x in support_entries)
            or not isinstance(raw_forbidden, list)
        ):
            return WikiConfig(), [
                Violation(
                    cfg_rel,
                    1,
                    "config-schema",
                    "core_pages and support_files must be string lists, and forbidden_patterns must be a list",
                )
            ]

        forbidden_compiled: list[ForbiddenPattern] = []
        for idx, entry in enumerate(raw_forbidden):
            if not isinstance(entry, dict) or not isinstance(entry.get("pattern"), str):
                return WikiConfig(), [
                    Violation(
                        cfg_rel,
                        1,
                        "config-schema",
                        f"forbidden_patterns[{idx}] must be an object with string 'pattern'",
                    )
                ]
            pat_text = entry["pattern"]
            msg_text = entry.get("message")
            if msg_text is not None and not isinstance(msg_text, str):
                return WikiConfig(), [
                    Violation(
                        cfg_rel,
                        1,
                        "config-schema",
                        f"forbidden_patterns[{idx}].message must be a string",
                    )
                ]
            try:
                compiled = re.compile(pat_text)
            except re.error as exc:
                return WikiConfig(), [
                    Violation(
                        cfg_rel,
                        1,
                        "config-schema",
                        f"Invalid regex in forbidden_patterns[{idx}]: {exc}",
                    )
                ]
            forbidden_compiled.append(
                ForbiddenPattern(
                    regex=compiled,
                    message=msg_text or f"Matched forbidden pattern: {pat_text}",
                )
            )

        core_paths, err1 = _expand_config_entries(root, core_entries, config_rel=cfg_rel)
        support_paths, err2 = _expand_config_entries(
            root, support_entries, config_rel=cfg_rel
        )
        if err1 or err2:
            return WikiConfig(), [*err1, *err2]

        ordered = _dedupe_paths([*core_paths, *support_paths])
        if not ordered:
            return WikiConfig(has_config_file=True), [
                Violation(
                    cfg_rel,
                    1,
                    "missing-target",
                    f"{cfg_rel} did not match any managed Code Wiki files",
                )
            ]
        return (
            WikiConfig(
                targets=ordered,
                core_resolved=frozenset(p.resolve() for p in core_paths),
                forbidden_patterns=tuple(forbidden_compiled),
                has_config_file=True,
            ),
            [],
        )

    # Zero-config conventional discovery
    core_candidates: list[Path] = []
    support_candidates: list[Path] = []

    for arch_rel in ("docs/architecture.md", "docs/design/architecture.md"):
        arch_path = root / arch_rel
        if arch_path.is_file():
            core_candidates.append(arch_path)

    for flow_dir_name in ("docs/flows", "docs/core-business-flows"):
        flows_dir = root / flow_dir_name
        if not flows_dir.is_dir():
            continue
        for md in sorted(flows_dir.glob("*.md")):
            if NUMBERED_FLOW_RE.match(md.name):
                core_candidates.append(md)
            else:
                support_candidates.append(md)
        diagrams_dir = flows_dir / "diagrams"
        if diagrams_dir.is_dir():
            support_candidates.extend(sorted(diagrams_dir.glob("*.md")))
            support_candidates.extend(sorted(diagrams_dir.glob("*.mmd")))
        codemaps_dir = flows_dir / "codemaps"
        if codemaps_dir.is_dir():
            support_candidates.extend(sorted(codemaps_dir.glob("*.md")))
            support_candidates.extend(sorted(codemaps_dir.glob("*.json")))

    ordered = _dedupe_paths([*core_candidates, *support_candidates])
    return (
        WikiConfig(
            targets=ordered,
            core_resolved=frozenset(p.resolve() for p in core_candidates),
            forbidden_patterns=(),
            has_config_file=False,
        ),
        [],
    )


def _dedupe_paths(paths: Sequence[Path]) -> list[Path]:
    seen: set[Path] = set()
    ordered: list[Path] = []
    for path in paths:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            ordered.append(path)
    return ordered


def default_managed_paths(repo_root: Path) -> list[Path]:
    cfg, _ = load_wiki_config(repo_root)
    return cfg.targets


def _count_lines(file_path: Path, cache: dict[Path, int]) -> int:
    resolved = file_path.resolve()
    if resolved not in cache:
        content = resolved.read_text(encoding="utf-8", errors="replace")
        cache[resolved] = len(content.splitlines())
    return cache[resolved]


def _commit_exists(repo_root: Path, sha: str, cache: dict[str, bool]) -> bool:
    if sha not in cache:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "cat-file", "-e", f"{sha}^{{commit}}"],
            capture_output=True,
            check=False,
        )
        cache[sha] = proc.returncode == 0
    return cache[sha]


def _is_shallow_repo(repo_root: Path, cache: dict[str, bool]) -> bool:
    key = "__is_shallow__"
    if key not in cache:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--is-shallow-repository"],
            capture_output=True,
            text=True,
            check=False,
        )
        cache[key] = proc.returncode == 0 and proc.stdout.strip() == "true"
    return cache[key]


def _is_core_wiki_page(
    repo_root: Path, file_path: Path, wiki_config: WikiConfig
) -> bool:
    resolved = file_path.resolve()
    if resolved in wiki_config.core_resolved:
        return True
    if wiki_config.has_config_file:
        return False
    rel = _display_path(repo_root, file_path)
    return rel in ("docs/architecture.md", "docs/design/architecture.md") or bool(
        NUMBERED_FLOW_RE.match(file_path.name)
    )


def _extract_markdown_link_specs(line: str) -> list[LinkSpec]:
    """Extract Markdown links from a single non-fenced line."""

    n = len(line)
    code_spans: list[tuple[int, int]] = []
    idx = 0
    while idx < n:
        if line[idx] == "`":
            run_end = idx
            while run_end < n and line[run_end] == "`":
                run_end += 1
            ticks = line[idx:run_end]
            close_pos = line.find(ticks, run_end)
            if close_pos != -1:
                after_close = close_pos + len(ticks)
                code_spans.append((idx, after_close))
                idx = after_close
                continue
            idx = run_end
            continue
        idx += 1

    def _inside_code(pos: int) -> bool:
        return any(s <= pos < e for s, e in code_spans)

    specs: list[LinkSpec] = []
    idx = 0
    while idx < n:
        open_bracket = line.find("[", idx)
        if open_bracket == -1:
            break
        if _inside_code(open_bracket) or (
            open_bracket > 0 and line[open_bracket - 1] == "\\"
        ):
            idx = open_bracket + 1
            continue

        start = open_bracket - 1 if (open_bracket > 0 and line[open_bracket - 1] == "!") else open_bracket
        pos = open_bracket + 1
        label_start = pos
        bracket_depth = 1
        label_end = -1
        while pos < n and bracket_depth > 0:
            ch = line[pos]
            if ch == "`":
                run_end = pos
                while run_end < n and line[run_end] == "`":
                    run_end += 1
                ticks = line[pos:run_end]
                close_pos = line.find(ticks, run_end)
                if close_pos != -1:
                    pos = close_pos + len(ticks)
                    continue
                pos = run_end
                continue
            if ch == "\\" and pos + 1 < n:
                pos += 2
                continue
            if ch == "[":
                bracket_depth += 1
            elif ch == "]":
                bracket_depth -= 1
                if bracket_depth == 0:
                    label_end = pos
                    pos += 1
                    break
            pos += 1

        if bracket_depth != 0 or pos >= n or line[pos] != "(":
            idx = start + 1
            continue

        label = line[label_start:label_end]
        pos += 1
        while pos < n and line[pos].isspace():
            pos += 1
        if pos >= n:
            break

        dest: str | None = None
        title: str | None = None
        if line[pos] == "<":
            pos += 1
            dest_chars: list[str] = []
            closed_angle = False
            while pos < n:
                ch = line[pos]
                if ch == "\\" and pos + 1 < n:
                    dest_chars.append(line[pos + 1])
                    pos += 2
                    continue
                if ch == ">":
                    closed_angle = True
                    pos += 1
                    break
                dest_chars.append(ch)
                pos += 1
            if not closed_angle:
                idx = start + 1
                continue
            dest = "".join(dest_chars).strip()
        else:
            dest_start = pos
            paren_depth = 0
            while pos < n:
                ch = line[pos]
                if ch == "\\" and pos + 1 < n:
                    pos += 2
                    continue
                if ch == "(":
                    paren_depth += 1
                elif ch == ")":
                    if paren_depth == 0:
                        break
                    paren_depth -= 1
                elif ch.isspace() and paren_depth == 0:
                    break
                pos += 1
            dest = line[dest_start:pos].strip()

        while pos < n and line[pos].isspace():
            pos += 1
        if pos < n and line[pos] in ('"', "'"):
            quote_char = line[pos]
            pos += 1
            title_chars: list[str] = []
            closed_quote = False
            while pos < n:
                if line[pos] == "\\" and pos + 1 < n:
                    title_chars.append(line[pos + 1])
                    pos += 2
                    continue
                if line[pos] == quote_char:
                    closed_quote = True
                    pos += 1
                    break
                title_chars.append(line[pos])
                pos += 1
            if not closed_quote:
                idx = start + 1
                continue
            title = "".join(title_chars)
            while pos < n and line[pos].isspace():
                pos += 1

        if pos >= n or line[pos] != ")":
            idx = start + 1
            continue
        pos += 1

        if dest is not None:
            specs.append(LinkSpec(label=label, destination=dest, title=title))
        idx = pos

    return specs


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


def _load_python_symbols(
    py_path: Path, cache: dict[Path, _PythonSymbolIndex]
) -> _PythonSymbolIndex:
    resolved = py_path.resolve()
    if resolved in cache:
        return cache[resolved]

    raw_bytes = resolved.read_bytes()
    if b"\x00" in raw_bytes:
        nul_line = raw_bytes.split(b"\x00", 1)[0].count(b"\n") + 1
        err_index = _PythonSymbolIndex(
            symbols={},
            parse_error=f"Python source contains NUL byte (line {nul_line})",
        )
        cache[resolved] = err_index
        return err_index

    source = raw_bytes.decode("utf-8", errors="replace")
    try:
        tree = ast.parse(source, filename=str(resolved))
    except SyntaxError as exc:
        err_line = f"line {exc.lineno}: " if exc.lineno else ""
        err_index = _PythonSymbolIndex(
            symbols={},
            parse_error=f"Python AST parse failed ({err_line}{exc.msg})",
        )
        cache[resolved] = err_index
        return err_index
    except ValueError as exc:
        err_index = _PythonSymbolIndex(
            symbols={},
            parse_error=f"Python AST parse failed ({exc})",
        )
        cache[resolved] = err_index
        return err_index

    symbols: dict[str, list[tuple[int, int]]] = {}

    def _record(name: str, span: tuple[int, int]) -> None:
        bucket = symbols.setdefault(name, [])
        if span not in bucket:
            bucket.append(span)

    def _visit_block(stmts: Sequence[ast.stmt], class_prefix: str | None) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                span = _node_span(stmt)
                _record(stmt.name, span)
                if class_prefix:
                    _record(f"{class_prefix}.{stmt.name}", span)
                _visit_block(stmt.body, None)
            elif isinstance(stmt, ast.ClassDef):
                span = _node_span(stmt)
                _record(stmt.name, span)
                qual = f"{class_prefix}.{stmt.name}" if class_prefix else stmt.name
                if class_prefix:
                    _record(qual, span)
                _visit_block(stmt.body, qual)
            elif class_prefix is None and isinstance(stmt, ast.Assign):
                span = _node_span(stmt)
                for tgt in stmt.targets:
                    for name in _iter_assign_target_names(tgt):
                        if UPPER_CONST_RE.match(name):
                            _record(name, span)
            elif class_prefix is None and isinstance(stmt, ast.AnnAssign):
                span = _node_span(stmt)
                for name in _iter_assign_target_names(stmt.target):
                    if UPPER_CONST_RE.match(name):
                        _record(name, span)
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
    result = _PythonSymbolIndex(symbols=symbols, parse_error=None)
    cache[resolved] = result
    return result


def _spans_overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] <= b[1] and b[0] <= a[1]


def _format_spans(spans: Sequence[tuple[int, int]]) -> str:
    return ", ".join(
        f"L{s}" if s == e else f"L{s}-L{e}" for s, e in spans
    )


def _parse_explicit_symbols(title: str | None) -> list[str] | None:
    if title is None:
        return None
    m = EXPLICIT_SYMBOL_TITLE_RE.match(title.strip())
    if not m:
        return None
    return [part.strip() for part in m.group(1).split(",") if part.strip()]


def _extract_label_symbol(label: str, target_path: Path) -> str | None:
    cleaned = label.strip()
    code_match = INLINE_CODE_RE.fullmatch(cleaned)
    if code_match:
        cleaned = code_match.group(2).strip()
    if cleaned.endswith("()"):
        cleaned = cleaned[:-2].strip()
    if not IDENT_TOKEN_RE.fullmatch(cleaned):
        return None
    if cleaned in {target_path.name, target_path.stem}:
        return None
    if LINE_NUMBER_TOKEN_RE.match(cleaned):
        return None
    return cleaned


def _extract_backtick_candidate_symbols(
    context_lines: Sequence[str], target_path: Path
) -> list[str]:
    candidates: list[str] = []
    seen: set[str] = set()
    stem = target_path.stem
    for text in context_lines:
        for match in INLINE_CODE_RE.finditer(text):
            snippet = match.group(2).strip()
            if not snippet:
                continue
            if "/" in snippet or "\\" in snippet:
                continue
            if FILE_NAME_IN_CODE_RE.search(snippet):
                continue
            for token_match in IDENT_TOKEN_RE.finditer(snippet):
                token = token_match.group(0)
                if token == stem or LINE_NUMBER_TOKEN_RE.match(token):
                    continue
                if token not in seen:
                    seen.add(token)
                    candidates.append(token)
                if "." in token:
                    tail = token.rsplit(".", 1)[-1]
                    if tail != stem and not LINE_NUMBER_TOKEN_RE.match(tail) and tail not in seen:
                        seen.add(tail)
                        candidates.append(tail)
    return candidates


def _line_links_to_file(
    doc_path: Path, line: str, target_resolved: Path
) -> bool:
    for spec in _extract_markdown_link_specs(line):
        dest = spec.destination
        if not dest or dest.startswith("#") or dest.startswith(IGNORED_SCHEMES):
            continue
        target_part, _, _ = dest.partition("#")
        decoded = unquote(target_part)
        if not decoded or Path(decoded).is_absolute():
            continue
        if (doc_path.parent / decoded).resolve() == target_resolved:
            return True
    return False


def _collect_list_context_lines(
    doc_path: Path,
    lines: Sequence[str],
    start_idx: int,
    target_resolved: Path,
) -> list[str]:
    base_line = lines[start_idx]
    if base_line.lstrip().startswith("|"):
        for cell in base_line.split("|"):
            if _line_links_to_file(doc_path, cell, target_resolved):
                return [cell]
        return [base_line]

    context = [base_line]
    item_match = LIST_ITEM_RE.match(base_line)
    if not item_match:
        return context

    base_indent = len(item_match.group(1).expandtabs(4))
    j = start_idx + 1
    total = len(lines)
    while j < total:
        nxt = lines[j]
        if FENCE_RE.match(nxt) or not nxt.strip():
            break
        nxt_indent = len(nxt.expandtabs(4)) - len(nxt.lstrip().expandtabs(4))
        if nxt_indent <= base_indent:
            break
        if _line_links_to_file(doc_path, nxt, target_resolved):
            j += 1
            while j < total:
                sub = lines[j]
                if FENCE_RE.match(sub) or not sub.strip():
                    break
                sub_indent = len(sub.expandtabs(4)) - len(sub.lstrip().expandtabs(4))
                if sub_indent <= nxt_indent:
                    break
                j += 1
            continue
        context.append(nxt)
        j += 1
    return context


def _collect_doc_source_drifts(
    repo_root: Path,
    doc_rel: str,
    *,
    baseline_sha: str,
    referenced_sources: dict[str, int],
) -> list[Violation]:
    if not referenced_sources:
        return []

    tracked_paths = list(referenced_sources.keys())
    changed: set[str] = set()

    status_proc = subprocess.run(
        [
            "git",
            "--literal-pathspecs",
            "-C",
            str(repo_root),
            "status",
            "--porcelain",
            "-z",
            "-uall",
            "--",
            *tracked_paths,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if status_proc.returncode == 0 and status_proc.stdout:
        entries = status_proc.stdout.split("\0")
        idx = 0
        while idx < len(entries):
            entry = entries[idx]
            if len(entry) > 3:
                xy = entry[:2]
                changed.add(entry[3:])
                if "R" in xy or "C" in xy:
                    idx += 1
                    if idx < len(entries) and entries[idx]:
                        changed.add(entries[idx])
            idx += 1

    diff_proc = subprocess.run(
        [
            "git",
            "--literal-pathspecs",
            "-C",
            str(repo_root),
            "diff",
            "--name-only",
            "-z",
            f"{baseline_sha}..HEAD",
            "--",
            *tracked_paths,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if diff_proc.returncode == 0 and diff_proc.stdout:
        for token in diff_proc.stdout.split("\0"):
            if token:
                changed.add(token)

    drifts: list[Violation] = []
    for src_rel, first_line in referenced_sources.items():
        if src_rel in changed:
            drifts.append(
                Violation(
                    doc_rel,
                    first_line,
                    "source-drift",
                    f"Referenced source {src_rel} changed since baseline {baseline_sha}; review doc and refresh baseline SHA",
                )
            )
    return drifts


def _verify_markdown_file(
    repo_root: Path,
    file_path: Path,
    *,
    wiki_config: WikiConfig,
    skip_git_check: bool,
    line_cache: dict[Path, int],
    commit_cache: dict[str, bool],
    ast_cache: dict[Path, _PythonSymbolIndex],
) -> tuple[list[Violation], list[Violation]]:
    violations: list[Violation] = []
    drift_warnings: list[Violation] = []
    rel = _display_path(repo_root, file_path)
    text = file_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    is_core = _is_core_wiki_page(repo_root, file_path, wiki_config)
    active_fence_char: str | None = None
    active_fence_len = 0
    active_fence_start = 0
    in_mermaid_fence = False
    has_closed_mermaid = False
    baseline_found = False
    valid_baseline_sha: str | None = None
    referenced_sources: dict[str, int] = {}

    for idx, line in enumerate(lines):
        lineno = idx + 1
        path_match = MACHINE_PATH_RE.search(line)
        if path_match:
            violations.append(
                Violation(
                    rel,
                    lineno,
                    "machine-path",
                    f"Developer machine hardcoded path is forbidden ({path_match.group(1)})",
                )
            )

        for fp in wiki_config.forbidden_patterns:
            if fp.regex.search(line):
                violations.append(
                    Violation(rel, lineno, "forbidden-pattern", fp.message)
                )

        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker, info = fence_match.group(1), fence_match.group(2).strip()
            marker_char = marker[0]
            marker_len = len(marker)
            if active_fence_char is None:
                active_fence_char = marker_char
                active_fence_len = marker_len
                active_fence_start = lineno
                in_mermaid_fence = info.lower().split()[0:1] == ["mermaid"]
            elif (
                marker_char == active_fence_char
                and marker_len >= active_fence_len
                and not info
            ):
                if in_mermaid_fence:
                    has_closed_mermaid = True
                active_fence_char = None
                active_fence_len = 0
                active_fence_start = 0
                in_mermaid_fence = False
            continue

        if active_fence_char is not None:
            continue

        baseline_match = BASELINE_RE.search(line)
        if baseline_match:
            baseline_found = True
            sha = baseline_match.group(1) or baseline_match.group(3)
            if sha and not skip_git_check:
                if _commit_exists(repo_root, sha, commit_cache):
                    if valid_baseline_sha is None:
                        valid_baseline_sha = sha
                elif not _is_shallow_repo(repo_root, commit_cache):
                    violations.append(
                        Violation(
                            rel,
                            lineno,
                            "baseline-commit",
                            f"Code Wiki baseline commit {sha} does not exist in git history",
                        )
                    )

        line_py_anchors: dict[Path, list[tuple[int, int]]] = {}
        line_py_already_failed: set[Path] = set()
        line_py_explicitly_satisfied: set[Path] = set()

        for spec in _extract_markdown_link_specs(line):
            dest = spec.destination
            if not dest or dest.startswith("#") or dest.startswith(IGNORED_SCHEMES):
                continue

            target_part, sep, anchor = dest.partition("#")
            decoded_target = unquote(target_part)
            if not decoded_target:
                continue

            if Path(decoded_target).is_absolute():
                violations.append(
                    Violation(rel, lineno, "dead-link", f"Absolute file links are forbidden: {dest}")
                )
                continue

            resolved = (file_path.parent / decoded_target).resolve()
            if not _is_inside_repo(repo_root, resolved):
                violations.append(
                    Violation(
                        rel,
                        lineno,
                        "repo-escape",
                        f"Link escapes repository root: {dest}",
                    )
                )
                continue
            if not resolved.exists():
                violations.append(
                    Violation(rel, lineno, "dead-link", f"Target file does not exist: {dest}")
                )
                continue
            if resolved.is_dir():
                violations.append(
                    Violation(
                        rel,
                        lineno,
                        "directory-link",
                        f"Bare directory links are forbidden (link to a concrete file): {dest}",
                    )
                )
                continue
            if not resolved.is_file():
                violations.append(
                    Violation(rel, lineno, "dead-link", f"Target is not a regular file: {dest}")
                )
                continue

            target_rel = _display_path(repo_root, resolved)
            if is_core and resolved != file_path.resolve() and not target_rel.startswith("docs/"):
                referenced_sources.setdefault(target_rel, lineno)

            is_py_target = resolved.suffix.lower() == ".py"
            py_index: _PythonSymbolIndex | None = None
            if is_py_target:
                py_index = _load_python_symbols(resolved, ast_cache)
                if py_index.parse_error is not None:
                    if resolved not in line_py_already_failed:
                        violations.append(
                            Violation(
                                rel,
                                lineno,
                                "ast-parse",
                                f"{target_rel} {py_index.parse_error}",
                            )
                        )
                        line_py_already_failed.add(resolved)
                    continue

            anchor_span: tuple[int, int] | None = None
            anchor_decoded = unquote(anchor).strip() if sep else ""
            if sep and anchor_decoded:
                line_match = LINE_ANCHOR_RE.match(anchor_decoded)
                if line_match:
                    start_line = int(line_match.group(1))
                    end_line = (
                        int(line_match.group(2))
                        if line_match.group(2) is not None
                        else start_line
                    )
                    max_lines = _count_lines(resolved, line_cache)
                    if (
                        start_line < 1
                        or end_line < start_line
                        or end_line > max_lines
                    ):
                        violations.append(
                            Violation(
                                rel,
                                lineno,
                                "line-anchor",
                                f"Line anchor #{anchor_decoded} out of bounds [1, {max_lines}]: {target_part}",
                            )
                        )
                        line_py_already_failed.add(resolved)
                        continue
                    anchor_span = (start_line, end_line)
                elif anchor_decoded.startswith("L") and any(
                    ch.isdigit() for ch in anchor_decoded
                ):
                    violations.append(
                        Violation(
                            rel,
                            lineno,
                            "line-anchor",
                            f"Malformed line anchor #{anchor_decoded}: {dest}",
                        )
                    )
                    line_py_already_failed.add(resolved)
                    continue

            explicit_syms = _parse_explicit_symbols(spec.title)
            if explicit_syms is not None:
                if not is_py_target or py_index is None:
                    violations.append(
                        Violation(
                            rel,
                            lineno,
                            "ast-symbol-drift",
                            f"Explicit symbol binding is only supported on Python (.py) targets: {dest}",
                        )
                    )
                    continue
                if not explicit_syms:
                    violations.append(
                        Violation(
                            rel,
                            lineno,
                            "ast-symbol-drift",
                            f"Explicit symbol binding cannot be empty: {spec.title!r}",
                        )
                    )
                    line_py_already_failed.add(resolved)
                    continue
                if anchor_span is None:
                    violations.append(
                        Violation(
                            rel,
                            lineno,
                            "ast-symbol-drift",
                            f"Explicit symbol binding {spec.title!r} requires a #L line anchor: {dest}",
                        )
                    )
                    line_py_already_failed.add(resolved)
                    continue

                explicit_ok = True
                for sym_name in explicit_syms:
                    spans = py_index.symbols.get(sym_name)
                    if not spans:
                        explicit_ok = False
                        violations.append(
                            Violation(
                                rel,
                                lineno,
                                "ast-symbol-drift",
                                f"Explicit symbol {sym_name!r} not found in {target_rel}",
                            )
                        )
                        line_py_already_failed.add(resolved)
                    elif not any(_spans_overlap(anchor_span, sp) for sp in spans):
                        explicit_ok = False
                        violations.append(
                            Violation(
                                rel,
                                lineno,
                                "ast-symbol-drift",
                                f"Explicit symbol {sym_name!r} is at {_format_spans(spans)}, outside #{anchor_decoded} in {target_rel}",
                            )
                        )
                        line_py_already_failed.add(resolved)
                if explicit_ok:
                    line_py_explicitly_satisfied.add(resolved)
                continue

            if is_py_target and py_index is not None and anchor_span is not None:
                line_py_anchors.setdefault(resolved, []).append(anchor_span)
                lbl_sym = _extract_label_symbol(spec.label, resolved)
                if lbl_sym is not None:
                    spans = py_index.symbols.get(lbl_sym)
                    if spans and not any(_spans_overlap(anchor_span, sp) for sp in spans):
                        violations.append(
                            Violation(
                                rel,
                                lineno,
                                "ast-symbol-drift",
                                f"Link label symbol {lbl_sym!r} is at {_format_spans(spans)}, outside #{anchor_decoded} in {target_rel}",
                            )
                        )
                        line_py_already_failed.add(resolved)

        for py_resolved, anchor_spans in line_py_anchors.items():
            if (
                py_resolved in line_py_already_failed
                or py_resolved in line_py_explicitly_satisfied
            ):
                continue
            py_index = _load_python_symbols(py_resolved, ast_cache)
            if py_index.parse_error is not None:
                continue
            context_lines = _collect_list_context_lines(
                file_path, lines, idx, py_resolved
            )
            candidates = _extract_backtick_candidate_symbols(context_lines, py_resolved)
            matched = [sym for sym in candidates if sym in py_index.symbols]
            if not matched:
                continue
            has_overlap = any(
                _spans_overlap(anchor_sp, sym_sp)
                for sym in matched
                for sym_sp in py_index.symbols[sym]
                for anchor_sp in anchor_spans
            )
            if not has_overlap:
                py_rel = _display_path(repo_root, py_resolved)
                actual_desc = "; ".join(
                    f"{sym} ({_format_spans(py_index.symbols[sym])})"
                    for sym in matched
                )
                violations.append(
                    Violation(
                        rel,
                        lineno,
                        "ast-symbol-drift",
                        f"Context symbols outside {py_rel} anchor {_format_spans(anchor_spans)}; actual spans: {actual_desc}",
                    )
                )

    if active_fence_char is not None:
        violations.append(
            Violation(rel, active_fence_start, "unclosed-fence", "Unclosed fenced code block")
        )

    if is_core and not baseline_found:
        violations.append(
            Violation(
                rel,
                1,
                "baseline-header",
                "Missing Code Wiki baseline header (e.g. `Code Wiki Baseline: commit `<sha>` (Updated: `YYYY-MM-DD`)`)",
            )
        )
    if is_core and not has_closed_mermaid:
        violations.append(
            Violation(rel, 1, "mermaid-diagram", "Core page requires at least one closed ```mermaid block")
        )

    if is_core and not skip_git_check and valid_baseline_sha is not None:
        drift_warnings.extend(
            _collect_doc_source_drifts(
                repo_root,
                rel,
                baseline_sha=valid_baseline_sha,
                referenced_sources=referenced_sources,
            )
        )

    return violations, drift_warnings


def _verify_mermaid_file(
    repo_root: Path, file_path: Path, *, wiki_config: WikiConfig
) -> list[Violation]:
    violations: list[Violation] = []
    rel = _display_path(repo_root, file_path)
    lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    for idx, line in enumerate(lines, start=1):
        path_match = MACHINE_PATH_RE.search(line)
        if path_match:
            violations.append(
                Violation(
                    rel,
                    idx,
                    "machine-path",
                    f"Developer machine hardcoded path is forbidden ({path_match.group(1)})",
                )
            )
        for fp in wiki_config.forbidden_patterns:
            if fp.regex.search(line):
                violations.append(
                    Violation(rel, idx, "forbidden-pattern", fp.message)
                )
    return violations


def _verify_codemap_file(
    repo_root: Path,
    file_path: Path,
    *,
    wiki_config: WikiConfig,
    line_cache: dict[Path, int],
    ast_cache: dict[Path, _PythonSymbolIndex],
) -> list[Violation]:
    violations: list[Violation] = []
    rel = _display_path(repo_root, file_path)
    raw = file_path.read_text(encoding="utf-8", errors="replace")

    for idx, line in enumerate(raw.splitlines(), start=1):
        path_match = MACHINE_PATH_RE.search(line)
        if path_match:
            violations.append(
                Violation(
                    rel,
                    idx,
                    "machine-path",
                    f"Developer machine hardcoded path is forbidden ({path_match.group(1)})",
                )
            )
        for fp in wiki_config.forbidden_patterns:
            if fp.regex.search(line):
                violations.append(
                    Violation(rel, idx, "forbidden-pattern", fp.message)
                )

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        violations.append(
            Violation(rel, exc.lineno, "codemap-json", f"JSON syntax error: {exc.msg}")
        )
        return violations

    if not isinstance(data, dict):
        violations.append(
            Violation(rel, 1, "codemap-schema", "Codemap root node must be a JSON object")
        )
        return violations

    traces = data.get("traces")
    if not isinstance(traces, list) or not traces:
        violations.append(
            Violation(rel, 1, "codemap-schema", "Codemap requires a non-empty traces array")
        )
        return violations

    for trace_idx, trace in enumerate(traces):
        if not isinstance(trace, dict):
            violations.append(
                Violation(
                    rel,
                    1,
                    "codemap-schema",
                    f"traces[{trace_idx}] must be a JSON object",
                )
            )
            continue
        trace_id = trace.get("id", trace_idx)
        locations = trace.get("locations")
        if not isinstance(locations, list) or not locations:
            violations.append(
                Violation(
                    rel,
                    1,
                    "codemap-schema",
                    f"trace {trace_id} requires a non-empty locations array",
                )
            )
            continue
        for loc_idx, loc in enumerate(locations):
            if not isinstance(loc, dict):
                violations.append(
                    Violation(
                        rel,
                        1,
                        "codemap-schema",
                        f"trace {trace_id} locations[{loc_idx}] must be a JSON object",
                    )
                )
                continue
            loc_id = loc.get("id", f"{trace_id}[{loc_idx}]")
            loc_path = loc.get("path")
            line_no = loc.get("lineNumber")

            if not isinstance(loc_path, str) or not loc_path.strip():
                violations.append(
                    Violation(
                        rel,
                        1,
                        "codemap-path",
                        f"location {loc_id} missing valid path string",
                    )
                )
                continue

            if MACHINE_PATH_RE.search(loc_path):
                continue
            if Path(loc_path).is_absolute():
                violations.append(
                    Violation(
                        rel,
                        1,
                        "machine-path",
                        f"location {loc_id} must use a repo-relative file path: {loc_path}",
                    )
                )
                continue

            resolved = (repo_root / loc_path).resolve()
            if not _is_inside_repo(repo_root, resolved):
                violations.append(
                    Violation(
                        rel,
                        1,
                        "repo-escape",
                        f"location {loc_id} escapes repository root: {loc_path}",
                    )
                )
                continue
            if not resolved.exists():
                violations.append(
                    Violation(
                        rel,
                        1,
                        "codemap-path",
                        f"location {loc_id} target does not exist: {loc_path}",
                    )
                )
                continue
            if not resolved.is_file():
                violations.append(
                    Violation(
                        rel,
                        1,
                        "codemap-path",
                        f"location {loc_id} must point to a regular file: {loc_path}",
                    )
                )
                continue

            if (
                isinstance(line_no, bool)
                or not isinstance(line_no, int)
                or line_no < 1
            ):
                violations.append(
                    Violation(
                        rel,
                        1,
                        "codemap-line",
                        f"location {loc_id} lineNumber invalid ({line_no!r}): {loc_path}",
                    )
                )
                continue

            max_lines = _count_lines(resolved, line_cache)
            if line_no > max_lines:
                violations.append(
                    Violation(
                        rel,
                        1,
                        "codemap-line",
                        f"location {loc_id} lineNumber={line_no} exceeds {max_lines} lines in {loc_path}",
                    )
                )
                continue

            loc_symbol = loc.get("symbol")
            if loc_symbol is not None:
                if not isinstance(loc_symbol, str) or not loc_symbol.strip():
                    violations.append(
                        Violation(
                            rel,
                            1,
                            "codemap-schema",
                            f"location {loc_id} symbol must be a non-empty string",
                        )
                    )
                    continue
                if resolved.suffix.lower() != ".py":
                    violations.append(
                        Violation(
                            rel,
                            1,
                            "ast-symbol-drift",
                            f"location {loc_id} symbol binding is only supported on .py targets: {loc_path}",
                        )
                    )
                    continue
                py_index = _load_python_symbols(resolved, ast_cache)
                if py_index.parse_error is not None:
                    violations.append(
                        Violation(
                            rel,
                            1,
                            "ast-parse",
                            f"location {loc_id} {loc_path} {py_index.parse_error}",
                        )
                    )
                    continue
                sym_clean = loc_symbol.strip()
                spans = py_index.symbols.get(sym_clean)
                if not spans:
                    violations.append(
                        Violation(
                            rel,
                            1,
                            "ast-symbol-drift",
                            f"location {loc_id} symbol {sym_clean!r} not found in {loc_path}",
                        )
                    )
                elif not any(s <= line_no <= e for s, e in spans):
                    violations.append(
                        Violation(
                            rel,
                            1,
                            "ast-symbol-drift",
                            f"location {loc_id} lineNumber={line_no} outside symbol {sym_clean!r} ({_format_spans(spans)}) in {loc_path}",
                        )
                    )

    return violations


def verify_paths_detailed(
    repo_root: Path,
    paths: Sequence[Path] | None = None,
    *,
    config_path: Path | None = None,
    skip_git_check: bool = False,
    fail_on_drift: bool = False,
) -> tuple[list[Violation], list[Violation]]:
    """Validate managed Code Wiki files and return `(violations, drift_warnings)`."""

    root = repo_root.resolve()
    wiki_config, config_errors = load_wiki_config(root, config_path)
    if config_errors:
        return config_errors, []

    if paths is not None:
        targets = list(paths)
    else:
        targets = list(wiki_config.targets)
        if not targets:
            return [
                Violation(
                    DEFAULT_CONFIG_FILENAME,
                    1,
                    "missing-target",
                    f"No managed Code Wiki files found; create docs/architecture.md, configure {DEFAULT_CONFIG_FILENAME}, or pass --paths",
                )
            ], []

    violations: list[Violation] = []
    drift_warnings: list[Violation] = []
    line_cache: dict[Path, int] = {}
    commit_cache: dict[str, bool] = {}
    ast_cache: dict[Path, _PythonSymbolIndex] = {}

    for raw_target in targets:
        target = raw_target if raw_target.is_absolute() else (root / raw_target)
        rel = _display_path(root, target)
        if not target.is_file():
            violations.append(
                Violation(rel, 1, "missing-target", f"Managed file does not exist: {rel}")
            )
            continue

        suffix = target.suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            violations.append(
                Violation(
                    rel,
                    1,
                    "unsupported-target",
                    f"Unsupported managed file suffix {suffix!r} (expected .md / .json / .mmd)",
                )
            )
            continue

        if suffix == ".md":
            md_violations, md_drifts = _verify_markdown_file(
                root,
                target,
                wiki_config=wiki_config,
                skip_git_check=skip_git_check,
                line_cache=line_cache,
                commit_cache=commit_cache,
                ast_cache=ast_cache,
            )
            violations.extend(md_violations)
            drift_warnings.extend(md_drifts)
        elif suffix == ".json":
            violations.extend(
                _verify_codemap_file(
                    root,
                    target,
                    wiki_config=wiki_config,
                    line_cache=line_cache,
                    ast_cache=ast_cache,
                )
            )
        elif suffix == ".mmd":
            violations.extend(
                _verify_mermaid_file(root, target, wiki_config=wiki_config)
            )

    if fail_on_drift and drift_warnings:
        violations.extend(drift_warnings)
        drift_warnings = []

    return violations, drift_warnings


def verify_paths(
    repo_root: Path,
    paths: Sequence[Path] | None = None,
    *,
    config_path: Path | None = None,
    skip_git_check: bool = False,
    fail_on_drift: bool = False,
) -> list[Violation]:
    """Validate managed Code Wiki files and return blocking violations."""

    violations, _ = verify_paths_detailed(
        repo_root,
        paths,
        config_path=config_path,
        skip_git_check=skip_git_check,
        fail_on_drift=fail_on_drift,
    )
    return violations


def _escape_gha_workflow_message(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _escape_gha_workflow_property(text: str) -> str:
    return (
        _escape_gha_workflow_message(text)
        .replace(":", "%3A")
        .replace(",", "%2C")
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Verify Code Wiki living documents, Mermaid diagrams, Codemap JSONs, Python AST symbols, and baseline source drift."
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Target repository root directory (defaults to current working directory)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional path to .code-wiki.json (relative to --root or absolute)",
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        type=Path,
        default=None,
        help="Explicit list of files to verify (relative to --root or absolute)",
    )
    parser.add_argument(
        "--skip-git-check",
        action="store_true",
        help="Skip git baseline commit existence and source-drift checks",
    )
    parser.add_argument(
        "--fail-on-drift",
        action="store_true",
        help="Promote source-drift warnings to blocking violations (exit code 1)",
    )
    args = parser.parse_args(argv)

    root = args.root.resolve()
    violations, drift_warnings = verify_paths_detailed(
        root,
        args.paths,
        config_path=args.config,
        skip_git_check=args.skip_git_check,
        fail_on_drift=args.fail_on_drift,
    )

    if drift_warnings:
        print(f"⚠️ Code Wiki detected {len(drift_warnings)} referenced source-drift notice(s):")
        in_github_actions = os.environ.get("GITHUB_ACTIONS") == "true"
        for item in drift_warnings:
            print(f"  - {item.path}:{item.line} [{item.rule}] {item.message}")
            if in_github_actions:
                escaped_file = _escape_gha_workflow_property(item.path)
                escaped_msg = _escape_gha_workflow_message(f"[{item.rule}] {item.message}")
                print(f"::warning file={escaped_file},line={item.line}::{escaped_msg}")

    if violations:
        print(f"❌ Code Wiki verification failed with {len(violations)} violation(s):")
        for item in violations:
            print(f"  - {item.path}:{item.line} [{item.rule}] {item.message}")
        return 1

    checked_count = (
        len(args.paths)
        if args.paths is not None
        else len(load_wiki_config(root, args.config)[0].targets)
    )
    print(f"✅ Code Wiki verification passed ({checked_count} file(s) checked, 0 violations)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
