#!/usr/bin/env python3
"""Zero-dependency `#L` line-anchor and Codemap `lineNumber` auto-sync engine.

Calibrates drifted Markdown `#L<start>[-L<end>]` source links and Codemap `.json`
`locations[].lineNumber` bindings against multi-language symbol spans indexed by
`symbol_indexers.py` using only the Python 3.10+ standard library.

Safety invariants:
1. Never modifies `Code Wiki Baseline` / `Code Wiki 基线` commit SHAs or dates.
2. Never modifies text inside fenced code blocks or inline backtick code spans.
3. Never modifies standalone `.mmd` Mermaid files.
4. Never guesses when a target file fails to parse or a symbol is missing or
   has multiple ambiguous definitions in the same file (records `AnchorSkip`).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from symbol_indexers import (  # noqa: E402
    SymbolIndex,
    load_file_symbols,
    supports_symbol_indexing,
)
from verify_code_wiki_links import (  # noqa: E402
    DEFAULT_CONFIG_FILENAME,
    FENCE_RE,
    IGNORED_SCHEMES,
    LINE_ANCHOR_RE,
    SUPPORTED_SUFFIXES,
    _collect_list_context_lines,
    _count_lines,
    _display_path,
    _extract_backtick_candidate_symbols,
    _extract_label_symbol,
    _format_spans,
    _is_inside_repo,
    _parse_explicit_symbols,
    _spans_overlap,
    load_wiki_config,
)


@dataclass(frozen=True)
class AnchorUpdate:
    doc_path: str
    line: int
    target_path: str
    old_anchor: str
    new_anchor: str
    symbols: tuple[str, ...]
    kind: str


@dataclass(frozen=True)
class AnchorSkip:
    doc_path: str
    line: int
    target_path: str
    old_anchor: str
    reason: str
    detail: str


@dataclass(frozen=True)
class SyncReport:
    checked_files: int
    modified_files: tuple[str, ...]
    updates: tuple[AnchorUpdate, ...]
    skips: tuple[AnchorSkip, ...]
    wrote: bool


@dataclass(frozen=True)
class _LinkSpan:
    label: str
    destination: str
    title: str | None
    frag_start: int | None
    frag_end: int | None


def _format_anchor(start_line: int, end_line: int) -> str:
    return f"L{start_line}" if start_line == end_line else f"L{start_line}-L{end_line}"


def _find_closing_backtick_run(line: str, search_from: int, tick_len: int) -> int:
    n = len(line)
    pos = search_from
    while pos < n:
        if line[pos] == "`":
            end = pos
            while end < n and line[end] == "`":
                end += 1
            if end - pos == tick_len:
                return pos
            pos = end
        else:
            pos += 1
    return -1


def _extract_markdown_link_spans(line: str) -> list[_LinkSpan]:
    """Extract Markdown links and exact `#fragment` character spans on a non-fenced line."""
    n = len(line)
    code_spans: list[tuple[int, int]] = []
    idx = 0
    while idx < n:
        if line[idx] == "`":
            run_end = idx
            while run_end < n and line[run_end] == "`":
                run_end += 1
            tick_len = run_end - idx
            close_pos = _find_closing_backtick_run(line, run_end, tick_len)
            if close_pos != -1:
                after_close = close_pos + tick_len
                code_spans.append((idx, after_close))
                idx = after_close
                continue
            idx = run_end
            continue
        idx += 1

    def _inside_code(pos: int) -> bool:
        return any(s <= pos < e for s, e in code_spans)

    specs: list[_LinkSpan] = []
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

        start = (
            open_bracket - 1
            if (open_bracket > 0 and line[open_bracket - 1] == "!")
            else open_bracket
        )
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
                tick_len = run_end - pos
                close_pos = _find_closing_backtick_run(line, run_end, tick_len)
                if close_pos != -1:
                    pos = close_pos + tick_len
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
        hash_pos: int | None = None
        raw_dest_end = pos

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
                    raw_dest_end = pos
                    pos += 1
                    break
                if ch == "#" and hash_pos is None:
                    hash_pos = pos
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
                elif ch == "#" and hash_pos is None:
                    hash_pos = pos
                pos += 1
            raw_dest_end = pos
            dest = line[dest_start:pos].strip()

        frag_start: int | None = None
        frag_end: int | None = None
        if hash_pos is not None:
            trimmed_end = raw_dest_end
            while trimmed_end > hash_pos and line[trimmed_end - 1].isspace():
                trimmed_end -= 1
            frag_start = hash_pos
            frag_end = trimmed_end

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
            specs.append(
                _LinkSpan(
                    label=label,
                    destination=dest,
                    title=title,
                    frag_start=frag_start,
                    frag_end=frag_end,
                )
            )
        idx = pos

    return specs


def _split_lines_preserving_endings(raw_text: str) -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for chunk in raw_text.splitlines(keepends=True):
        if chunk.endswith("\r\n"):
            pairs.append((chunk[:-2], "\r\n"))
        elif chunk.endswith("\n"):
            pairs.append((chunk[:-1], "\n"))
        elif chunk.endswith("\r"):
            pairs.append((chunk[:-1], "\r"))
        else:
            pairs.append((chunk, ""))
    return pairs


def _sync_markdown_file(
    repo_root: Path,
    file_path: Path,
    *,
    write: bool,
    line_cache: dict[Path, int],
    sym_cache: dict[Path, SymbolIndex],
) -> tuple[bool, list[AnchorUpdate], list[AnchorSkip]]:
    rel = _display_path(repo_root, file_path)
    raw_bytes = file_path.read_bytes()
    raw_text = raw_bytes.decode("utf-8", errors="replace")
    line_pairs = _split_lines_preserving_endings(raw_text)
    lines = [body for body, _ in line_pairs]

    updates: list[AnchorUpdate] = []
    skips: list[AnchorSkip] = []
    file_modified = False

    active_fence_char: str | None = None
    active_fence_len = 0

    for idx, line in enumerate(lines):
        lineno = idx + 1
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker, info = fence_match.group(1), fence_match.group(2).strip()
            marker_char = marker[0]
            marker_len = len(marker)
            if active_fence_char is None:
                active_fence_char = marker_char
                active_fence_len = marker_len
            elif (
                marker_char == active_fence_char
                and marker_len >= active_fence_len
                and not info
            ):
                active_fence_char = None
                active_fence_len = 0
            continue

        if active_fence_char is not None:
            continue

        link_spans = _extract_markdown_link_spans(line)
        if not link_spans:
            continue

        pending_line_updates: list[tuple[int, int, int, AnchorUpdate]] = []
        line_explicitly_satisfied: set[Path] = set()
        line_effective_spans: dict[Path, list[tuple[int, int]]] = {}
        mode3_candidates: list[
            tuple[int, _LinkSpan, Path, str, str, int, int, int, SymbolIndex]
        ] = []

        for link_idx, spec in enumerate(link_spans):
            dest = spec.destination
            if (
                not dest
                or dest.startswith("#")
                or dest.startswith(IGNORED_SCHEMES)
                or spec.frag_start is None
                or spec.frag_end is None
            ):
                continue

            target_part, sep, anchor = dest.partition("#")
            if not sep:
                continue
            decoded_target = unquote(target_part)
            if not decoded_target:
                continue

            anchor_decoded = unquote(anchor).strip()
            line_match = LINE_ANCHOR_RE.match(anchor_decoded)
            if not line_match:
                continue
            old_start = int(line_match.group(1))
            old_end = (
                int(line_match.group(2))
                if line_match.group(2) is not None
                else old_start
            )
            if old_start < 1 or old_end < old_start:
                continue

            explicit_syms = _parse_explicit_symbols(spec.title)
            is_symbol_candidate = (
                explicit_syms is not None
            ) or supports_symbol_indexing(Path(decoded_target))

            if Path(decoded_target).is_absolute():
                if is_symbol_candidate:
                    skips.append(
                        AnchorSkip(
                            doc_path=rel,
                            line=lineno,
                            target_path=decoded_target,
                            old_anchor=anchor_decoded,
                            reason="outside-repo",
                            detail=(
                                f"Target path escapes repository root "
                                f"(absolute path): {decoded_target}"
                            ),
                        )
                    )
                continue

            resolved = (file_path.parent / decoded_target).resolve()
            if not _is_inside_repo(repo_root, resolved):
                if is_symbol_candidate:
                    skips.append(
                        AnchorSkip(
                            doc_path=rel,
                            line=lineno,
                            target_path=decoded_target,
                            old_anchor=anchor_decoded,
                            reason="outside-repo",
                            detail=f"Target path escapes repository root: {decoded_target}",
                        )
                    )
                continue

            target_rel = _display_path(repo_root, resolved)
            if not resolved.is_file():
                if is_symbol_candidate:
                    skips.append(
                        AnchorSkip(
                            doc_path=rel,
                            line=lineno,
                            target_path=target_rel,
                            old_anchor=anchor_decoded,
                            reason="missing-target",
                            detail=f"Target file does not exist: {target_rel}",
                        )
                    )
                continue
            if not supports_symbol_indexing(resolved):
                continue

            sym_index = load_file_symbols(resolved, sym_cache)
            if sym_index.parse_error is not None:
                skips.append(
                    AnchorSkip(
                        doc_path=rel,
                        line=lineno,
                        target_path=target_rel,
                        old_anchor=anchor_decoded,
                        reason="parse-error",
                        detail=sym_index.parse_error,
                    )
                )
                continue

            total_lines = _count_lines(resolved, line_cache)

            # Mode 1: Explicit "symbol:..." / "symbols:..." title
            if explicit_syms is not None:
                if not explicit_syms:
                    skips.append(
                        AnchorSkip(
                            doc_path=rel,
                            line=lineno,
                            target_path=target_rel,
                            old_anchor=anchor_decoded,
                            reason="empty-symbol-title",
                            detail=f"Explicit symbol binding cannot be empty: {spec.title!r}",
                        )
                    )
                    continue

                unique_spans: list[tuple[int, int]] = []
                skip_link = False
                for sym_name in explicit_syms:
                    spans = sym_index.symbols.get(sym_name)
                    if not spans:
                        skips.append(
                            AnchorSkip(
                                doc_path=rel,
                                line=lineno,
                                target_path=target_rel,
                                old_anchor=anchor_decoded,
                                reason="missing-symbol",
                                detail=f"Symbol {sym_name!r} not found in {target_rel}",
                            )
                        )
                        skip_link = True
                    elif len(spans) > 1:
                        skips.append(
                            AnchorSkip(
                                doc_path=rel,
                                line=lineno,
                                target_path=target_rel,
                                old_anchor=anchor_decoded,
                                reason="ambiguous-symbol",
                                detail=(
                                    f"Symbol {sym_name!r} has multiple definitions "
                                    f"({_format_spans(spans)}) in {target_rel}"
                                ),
                            )
                        )
                        skip_link = True
                    else:
                        unique_spans.append(spans[0])

                if skip_link:
                    continue

                line_explicitly_satisfied.add(resolved)
                new_start = min(s for s, _ in unique_spans)
                new_end = max(e for _, e in unique_spans)
                if (old_start, old_end) != (new_start, new_end):
                    new_anchor = _format_anchor(new_start, new_end)
                    pending_line_updates.append(
                        (
                            link_idx,
                            spec.frag_start,
                            spec.frag_end,
                            AnchorUpdate(
                                doc_path=rel,
                                line=lineno,
                                target_path=target_rel,
                                old_anchor=anchor_decoded,
                                new_anchor=new_anchor,
                                symbols=tuple(dict.fromkeys(explicit_syms)),
                                kind="markdown",
                            ),
                        )
                    )
                continue

            # Mode 2: Implicit [label] symbol
            lbl_sym = _extract_label_symbol(spec.label, resolved)
            if lbl_sym is not None and lbl_sym in sym_index.symbols:
                spans = sym_index.symbols[lbl_sym]
                is_drifted = (old_end > total_lines) or not any(
                    _spans_overlap((old_start, old_end), sp) for sp in spans
                )
                if not is_drifted:
                    line_effective_spans.setdefault(resolved, []).append(
                        (old_start, old_end)
                    )
                    continue
                if len(spans) > 1:
                    skips.append(
                        AnchorSkip(
                            doc_path=rel,
                            line=lineno,
                            target_path=target_rel,
                            old_anchor=anchor_decoded,
                            reason="ambiguous-symbol",
                            detail=(
                                f"Symbol {lbl_sym!r} has multiple definitions "
                                f"({_format_spans(spans)}) in {target_rel}"
                            ),
                        )
                    )
                    continue
                s, e = spans[0]
                line_effective_spans.setdefault(resolved, []).append((s, e))
                if (old_start, old_end) != (s, e):
                    new_anchor = _format_anchor(s, e)
                    pending_line_updates.append(
                        (
                            link_idx,
                            spec.frag_start,
                            spec.frag_end,
                            AnchorUpdate(
                                doc_path=rel,
                                line=lineno,
                                target_path=target_rel,
                                old_anchor=anchor_decoded,
                                new_anchor=new_anchor,
                                symbols=(lbl_sym,),
                                kind="markdown",
                            ),
                        )
                    )
                continue

            # Defer Mode 3 until all Mode 1 / Mode 2 links on this line are classified
            line_effective_spans.setdefault(resolved, []).append((old_start, old_end))
            mode3_candidates.append(
                (
                    link_idx,
                    spec,
                    resolved,
                    target_rel,
                    anchor_decoded,
                    old_start,
                    old_end,
                    total_lines,
                    sym_index,
                )
            )

        # Mode 3: Implicit list/table backtick context symbols
        for (
            link_idx,
            spec,
            resolved,
            target_rel,
            anchor_decoded,
            old_start,
            old_end,
            total_lines,
            sym_index,
        ) in mode3_candidates:
            if resolved in line_explicitly_satisfied and old_end <= total_lines:
                continue
            assert spec.frag_start is not None and spec.frag_end is not None

            context_lines = _collect_list_context_lines(
                file_path, lines, idx, resolved
            )
            candidates = _extract_backtick_candidate_symbols(context_lines, resolved)
            raw_matched = [s for s in candidates if s in sym_index.symbols]
            qualified_suffixes = {
                s.split("::")[-1] if "::" in s else s.split(".")[-1]
                for s in raw_matched
                if "::" in s or "." in s
            }
            matched = [
                s
                for s in raw_matched
                if ("::" in s or "." in s or s not in qualified_suffixes)
            ]
            if not matched:
                continue

            in_bound_spans = [
                sp
                for sp in line_effective_spans.get(resolved, [])
                if sp[1] <= total_lines
            ]
            has_overlap = (old_end <= total_lines) and any(
                _spans_overlap(eff_sp, sym_sp)
                for m in matched
                for sym_sp in sym_index.symbols[m]
                for eff_sp in in_bound_spans
            )
            if has_overlap:
                continue

            ambiguous_syms = [m for m in matched if len(sym_index.symbols[m]) > 1]
            if ambiguous_syms:
                for m in ambiguous_syms:
                    skips.append(
                        AnchorSkip(
                            doc_path=rel,
                            line=lineno,
                            target_path=target_rel,
                            old_anchor=anchor_decoded,
                            reason="ambiguous-symbol",
                            detail=(
                                f"Symbol {m!r} has multiple definitions "
                                f"({_format_spans(sym_index.symbols[m])}) in {target_rel}"
                            ),
                        )
                    )
                continue

            min_s = min(sym_index.symbols[m][0][0] for m in matched)
            max_e = max(sym_index.symbols[m][0][1] for m in matched)
            matched_set = set(matched)
            overlaps_other = (1 <= old_start <= old_end <= total_lines) and any(
                sp == (old_start, old_end) and not (sp[0] <= min_s and max_e <= sp[1])
                for sym_name, sp_list in sym_index.symbols.items()
                if sym_name not in matched_set
                for sp in sp_list
            )
            if overlaps_other:
                new_start = min(old_start, min_s)
                new_end = max(old_end, max_e)
            else:
                new_start = min_s
                new_end = max_e

            eff_list = line_effective_spans.setdefault(resolved, [])
            for idx_sp, sp in enumerate(eff_list):
                if sp == (old_start, old_end):
                    eff_list[idx_sp] = (new_start, new_end)
                    break
            else:
                eff_list.append((new_start, new_end))

            if (old_start, old_end) != (new_start, new_end):
                new_anchor = _format_anchor(new_start, new_end)
                pending_line_updates.append(
                    (
                        link_idx,
                        spec.frag_start,
                        spec.frag_end,
                        AnchorUpdate(
                            doc_path=rel,
                            line=lineno,
                            target_path=target_rel,
                            old_anchor=anchor_decoded,
                            new_anchor=new_anchor,
                            symbols=tuple(matched),
                            kind="markdown",
                        ),
                    )
                )

        if pending_line_updates:
            file_modified = True
            for _, _, _, upd in sorted(pending_line_updates, key=lambda item: item[0]):
                updates.append(upd)
            new_line = line
            for _, f_start, f_end, upd in sorted(
                pending_line_updates, key=lambda item: item[1], reverse=True
            ):
                new_line = f"{new_line[:f_start]}#{upd.new_anchor}{new_line[f_end:]}"
            lines[idx] = new_line

    if file_modified and write:
        rebuilt = "".join(
            f"{body}{ending}"
            for body, (_, ending) in zip(lines, line_pairs, strict=True)
        )
        file_path.write_bytes(rebuilt.encode("utf-8"))

    return file_modified, updates, skips


def _locate_json_symbol_line(
    raw_lines: Sequence[str], sym_name: str, start_cursor: int
) -> tuple[int, int]:
    needle = json.dumps(sym_name, ensure_ascii=False)
    for idx in range(start_cursor, len(raw_lines)):
        if needle in raw_lines[idx]:
            return idx + 1, idx + 1
    for idx, text in enumerate(raw_lines):
        if needle in text:
            return idx + 1, start_cursor
    return 1, start_cursor


def _sync_codemap_file(
    repo_root: Path,
    file_path: Path,
    *,
    write: bool,
    sym_cache: dict[Path, SymbolIndex],
) -> tuple[bool, list[AnchorUpdate], list[AnchorSkip]]:
    rel = _display_path(repo_root, file_path)
    raw = file_path.read_text(encoding="utf-8", errors="replace")
    raw_lines = raw.splitlines()

    updates: list[AnchorUpdate] = []
    skips: list[AnchorSkip] = []
    file_modified = False

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        skips.append(
            AnchorSkip(
                doc_path=rel,
                line=exc.lineno,
                target_path=rel,
                old_anchor="",
                reason="parse-error",
                detail=f"JSON syntax error: {exc.msg}",
            )
        )
        return False, updates, skips

    if not isinstance(payload, dict):
        return False, updates, skips
    traces = payload.get("traces")
    if not isinstance(traces, list):
        return False, updates, skips

    line_cursor = 0
    for trace in traces:
        if not isinstance(trace, dict):
            continue
        locations = trace.get("locations")
        if not isinstance(locations, list):
            continue
        for loc in locations:
            if not isinstance(loc, dict):
                continue
            raw_sym = loc.get("symbol")
            if not isinstance(raw_sym, str) or not raw_sym.strip():
                continue
            sym_name = raw_sym.strip()
            loc_line, line_cursor = _locate_json_symbol_line(
                raw_lines, sym_name, line_cursor
            )

            line_num = loc.get("lineNumber")
            old_anchor_str = f"L{line_num}" if line_num is not None else ""

            loc_path = loc.get("path")
            if not isinstance(loc_path, str) or not loc_path.strip():
                skips.append(
                    AnchorSkip(
                        doc_path=rel,
                        line=loc_line,
                        target_path=str(loc_path or ""),
                        old_anchor=old_anchor_str,
                        reason="outside-repo",
                        detail=(
                            f"Codemap location missing valid repo-relative path "
                            f"for symbol {sym_name!r}"
                        ),
                    )
                )
                continue
            if Path(loc_path).is_absolute():
                skips.append(
                    AnchorSkip(
                        doc_path=rel,
                        line=loc_line,
                        target_path=loc_path,
                        old_anchor=old_anchor_str,
                        reason="outside-repo",
                        detail=(
                            f"Codemap location path escapes repository root "
                            f"(absolute path): {loc_path}"
                        ),
                    )
                )
                continue

            resolved = (repo_root / loc_path).resolve()
            if not _is_inside_repo(repo_root, resolved):
                skips.append(
                    AnchorSkip(
                        doc_path=rel,
                        line=loc_line,
                        target_path=loc_path,
                        old_anchor=old_anchor_str,
                        reason="outside-repo",
                        detail=f"Codemap location path escapes repository root: {loc_path}",
                    )
                )
                continue

            target_rel = _display_path(repo_root, resolved)
            if not resolved.is_file():
                skips.append(
                    AnchorSkip(
                        doc_path=rel,
                        line=loc_line,
                        target_path=target_rel,
                        old_anchor=old_anchor_str,
                        reason="missing-target",
                        detail=f"Codemap target file does not exist: {target_rel}",
                    )
                )
                continue
            if not supports_symbol_indexing(resolved):
                continue

            sym_index = load_file_symbols(resolved, sym_cache)
            if sym_index.parse_error is not None:
                skips.append(
                    AnchorSkip(
                        doc_path=rel,
                        line=loc_line,
                        target_path=target_rel,
                        old_anchor=old_anchor_str,
                        reason="parse-error",
                        detail=sym_index.parse_error,
                    )
                )
                continue

            spans = sym_index.symbols.get(sym_name)
            if not spans:
                skips.append(
                    AnchorSkip(
                        doc_path=rel,
                        line=loc_line,
                        target_path=target_rel,
                        old_anchor=old_anchor_str,
                        reason="missing-symbol",
                        detail=f"Symbol {sym_name!r} not found in {target_rel}",
                    )
                )
                continue

            if len(spans) > 1:
                skips.append(
                    AnchorSkip(
                        doc_path=rel,
                        line=loc_line,
                        target_path=target_rel,
                        old_anchor=old_anchor_str,
                        reason="ambiguous-symbol",
                        detail=(
                            f"Symbol {sym_name!r} has multiple definitions "
                            f"({_format_spans(spans)}) in {target_rel}"
                        ),
                    )
                )
                continue

            s, e = spans[0]
            if not (
                isinstance(line_num, int)
                and not isinstance(line_num, bool)
                and s <= line_num <= e
            ):
                loc["lineNumber"] = s
                file_modified = True
                updates.append(
                    AnchorUpdate(
                        doc_path=rel,
                        line=loc_line,
                        target_path=target_rel,
                        old_anchor=old_anchor_str,
                        new_anchor=f"L{s}",
                        symbols=(sym_name,),
                        kind="codemap",
                    )
                )

    if file_modified and write:
        serialized = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        file_path.write_text(serialized, encoding="utf-8")

    return file_modified, updates, skips


def sync_anchors(
    repo_root: Path,
    paths: Sequence[Path] | None = None,
    *,
    config_path: Path | None = None,
    write: bool = False,
) -> SyncReport:
    """Calibrate drifted Markdown `#L` line anchors and Codemap `lineNumber` bindings."""
    root = repo_root.resolve()
    wiki_config, config_errors = load_wiki_config(root, config_path)
    if config_errors:
        joined = "; ".join(
            f"{v.path}:{v.line} [{v.rule}] {v.message}" for v in config_errors
        )
        raise ValueError(f"Code Wiki configuration error: {joined}")

    if paths is not None:
        raw_targets = list(paths)
    else:
        raw_targets = list(wiki_config.targets)
        if not raw_targets:
            raise ValueError(
                f"No managed Code Wiki files found; create docs/architecture.md, "
                f"configure {DEFAULT_CONFIG_FILENAME}, or pass --paths"
            )

    deduped_targets: list[Path] = []
    seen_resolved: set[Path] = set()
    for raw_target in raw_targets:
        candidate = raw_target if raw_target.is_absolute() else (root / raw_target)
        rel = _display_path(root, candidate)
        resolved = candidate.resolve()
        if not _is_inside_repo(root, resolved):
            raise ValueError(f"Managed file escapes repository root: {rel}")
        if not candidate.is_file():
            raise ValueError(f"Managed file does not exist: {rel}")
        suffix = candidate.suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            raise ValueError(
                f"Unsupported managed file suffix {suffix!r} "
                f"(expected .md / .json / .mmd): {rel}"
            )
        if resolved not in seen_resolved:
            seen_resolved.add(resolved)
            deduped_targets.append(candidate)

    line_cache: dict[Path, int] = {}
    sym_cache: dict[Path, SymbolIndex] = {}
    modified_files: list[str] = []
    all_updates: list[AnchorUpdate] = []
    all_skips: list[AnchorSkip] = []

    for target in deduped_targets:
        suffix = target.suffix.lower()
        rel = _display_path(root, target)
        if suffix == ".md":
            changed, file_updates, file_skips = _sync_markdown_file(
                root,
                target,
                write=write,
                line_cache=line_cache,
                sym_cache=sym_cache,
            )
            if changed:
                modified_files.append(rel)
            all_updates.extend(file_updates)
            all_skips.extend(file_skips)
        elif suffix == ".json":
            changed, file_updates, file_skips = _sync_codemap_file(
                root,
                target,
                write=write,
                sym_cache=sym_cache,
            )
            if changed:
                modified_files.append(rel)
            all_updates.extend(file_updates)
            all_skips.extend(file_skips)
        elif suffix == ".mmd":
            # Safety invariant: never modify standalone .mmd files
            continue

    return SyncReport(
        checked_files=len(deduped_targets),
        modified_files=tuple(modified_files),
        updates=tuple(all_updates),
        skips=tuple(all_skips),
        wrote=write,
    )


def _build_sync_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description=(
            "Auto-calibrate drifted Code Wiki Markdown #L line anchors and "
            "Codemap JSON lineNumber symbol bindings."
        ),
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path("."),
        help="Target repository root directory (default: .)",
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
        help="Explicit list of managed files to sync (relative to --root or absolute)",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Apply anchor updates in place (default: dry-run preview)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if any out-of-sync anchors or unresolved skips exist",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format: text or json (default: text)",
    )
    return parser


def _format_report_json(report: SyncReport) -> str:
    payload = {
        "checked_files": report.checked_files,
        "modified_files": list(report.modified_files),
        "wrote": report.wrote,
        "in_sync": len(report.updates) == 0 and len(report.skips) == 0,
        "updates": [
            {
                "doc_path": u.doc_path,
                "line": u.line,
                "target_path": u.target_path,
                "old_anchor": u.old_anchor,
                "new_anchor": u.new_anchor,
                "symbols": list(u.symbols),
                "kind": u.kind,
            }
            for u in report.updates
        ],
        "skips": [
            {
                "doc_path": s.doc_path,
                "line": s.line,
                "target_path": s.target_path,
                "old_anchor": s.old_anchor,
                "reason": s.reason,
                "detail": s.detail,
            }
            for s in report.skips
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _format_report_text(report: SyncReport, *, check_mode: bool) -> str:
    out_lines: list[str] = []
    if report.skips:
        out_lines.append(
            f"⚠️ Code Wiki anchor sync skipped {len(report.skips)} anchor(s):"
        )
        for item in report.skips:
            anchor_part = f"#{item.old_anchor}" if item.old_anchor else ""
            out_lines.append(
                f"  - {item.doc_path}:{item.line} [{item.reason}] "
                f"{item.target_path}{anchor_part}: {item.detail}"
            )

    if report.updates:
        if report.wrote:
            out_lines.append(
                f"✅ Applied {len(report.updates)} anchor update(s) across "
                f"{len(report.modified_files)}/{report.checked_files} file(s):"
            )
        elif check_mode:
            out_lines.append(
                f"❌ Detected {len(report.updates)} out-of-sync anchor(s) across "
                f"{len(report.modified_files)}/{report.checked_files} file(s):"
            )
        else:
            out_lines.append(
                f"🔍 Dry-run: {len(report.updates)} anchor update(s) available across "
                f"{len(report.modified_files)}/{report.checked_files} file(s) (pass --write to apply):"
            )
        for upd in report.updates:
            syms = f" ({', '.join(upd.symbols)})" if upd.symbols else ""
            out_lines.append(
                f"  - {upd.doc_path}:{upd.line} [{upd.kind}] {upd.target_path}: "
                f"{upd.old_anchor} -> {upd.new_anchor}{syms}"
            )
    elif check_mode and report.skips:
        out_lines.append(
            f"❌ Code Wiki anchor sync check failed "
            f"({len(report.skips)} unresolved skip(s) across {report.checked_files} file(s) checked)"
        )
    else:
        out_lines.append(
            f"✅ Code Wiki anchors are in sync ({report.checked_files} file(s) checked, 0 updates)"
        )

    return "\n".join(out_lines) + "\n"


def run_sync_cli(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint for `code_wiki.py sync` and standalone `anchor_sync.py`."""
    parser = _build_sync_parser()
    args = parser.parse_args(argv)

    if args.write and args.check:
        print(
            "❌ Cannot combine --write and --check in the same sync invocation.",
            file=sys.stderr,
        )
        return 2

    root = args.root.resolve()
    try:
        report = sync_anchors(
            root,
            args.paths,
            config_path=args.config,
            write=args.write,
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        sys.stdout.write(_format_report_json(report))
    else:
        sys.stdout.write(_format_report_text(report, check_mode=args.check))

    if args.check:
        return 1 if (report.updates or report.skips) else 0
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    return run_sync_cli(argv)


if __name__ == "__main__":
    sys.exit(main())
