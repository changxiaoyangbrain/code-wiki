#!/usr/bin/env python3
"""Reverse Source<->Doc Impact Analyzer & Single-File Interactive HTML Portal.

Provides pure-stdlib (Python 3.10+) reverse cross-reference indexing (`impact`)
and zero-XSS offline-capable single-file HTML Wiki export (`export`) for
Code Wiki repositories.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from symbol_indexers import (  # noqa: E402
    SymbolIndex,
    load_file_symbols,
    supports_symbol_indexing,
)
from verify_code_wiki_links import (  # noqa: E402
    BASELINE_RE,
    FENCE_RE,
    IGNORED_SCHEMES,
    LINE_ANCHOR_RE,
    WikiConfig,
    _collect_list_context_lines,
    _extract_backtick_candidate_symbols,
    _extract_label_symbol,
    _extract_markdown_link_specs,
    _is_core_wiki_page,
    _parse_explicit_symbols,
    _spans_overlap,
    load_wiki_config,
)

DEFAULT_MERMAID_CDN_URL = (
    "https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"
)

_ATX_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)(?:\s+#+\s*)?$")
_HR_RE = re.compile(r"^\s{0,3}(?:-\s*-\s*-[-\s]*|\*\s*\*\s*\*[\*\s]*|_\s*_\s*_[_\s]*)$")
_UL_ITEM_RE = re.compile(r"^(\s*)([-*+])\s+(.*)$")
_OL_ITEM_RE = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_TABLE_SEP_CELL_RE = re.compile(r"^:?-{3,}:?$")
_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_ALLOWED_WEB_SCHEMES = ("http://", "https://", "mailto:")
_ZERO_SHA_RE = re.compile(r"^0{7,40}$")
_SCP_USER_HOST_RE = re.compile(r"^(?:[^@/\s]+@)([A-Za-z0-9.-]+):([^:\s]+)$")
_SCP_DOTTED_HOST_RE = re.compile(
    r"^([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+):([A-Za-z0-9._/-]+)$"
)
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


@dataclass(frozen=True)
class DocReference:
    doc_path: str
    section: str
    doc_line: int
    source_path: str
    start_line: int | None
    end_line: int | None
    symbols: tuple[str, ...]


@dataclass(frozen=True)
class WikiXref:
    by_source: dict[str, list[DocReference]]
    by_doc: dict[str, list[DocReference]]
    intra_wiki_links: dict[str, list[str]]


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


def _clean_repo_url_path(raw_path: str) -> str | None:
    stripped = raw_path.split("?", 1)[0].split("#", 1)[0].strip()
    stripped = stripped.rstrip("/")
    if stripped.endswith(".git"):
        stripped = stripped[:-4].rstrip("/")
    if not stripped or stripped == "/":
        return None
    if not stripped.startswith("/"):
        stripped = "/" + stripped
    return stripped


def normalize_repo_web_url(raw_url: str | None) -> str | None:
    """Normalize a Git HTTP(S) or SSH remote URL into a credential-free HTTPS web URL."""
    if raw_url is None:
        return None
    cleaned = _CTRL_CHARS_RE.sub("", raw_url).strip()
    if not cleaned:
        return None

    if "://" in cleaned:
        parts = urlsplit(cleaned)
        scheme = parts.scheme.lower()
        if scheme in ("http", "https"):
            host_port = parts.netloc.rpartition("@")[2].strip()
            if not host_port or host_port.startswith(":"):
                return None
            norm_path = _clean_repo_url_path(parts.path)
            if norm_path is None:
                return None
            return urlunsplit((scheme, host_port, norm_path, "", ""))
        if scheme in ("ssh", "git+ssh", "git"):
            hostname = parts.hostname
            if not hostname:
                return None
            norm_path = _clean_repo_url_path(parts.path)
            if norm_path is None:
                return None
            return f"https://{hostname}{norm_path}"
        return None

    m_scp = _SCP_USER_HOST_RE.match(cleaned) or _SCP_DOTTED_HOST_RE.match(cleaned)
    if m_scp:
        host = m_scp.group(1).strip()
        norm_path = _clean_repo_url_path(m_scp.group(2))
        if not host or norm_path is None:
            return None
        return f"https://{host}{norm_path}"

    return None


def _detect_git_head_sha(repo_root: Path, *, short: bool = True) -> str | None:
    cmd = ["git", "-C", str(repo_root), "rev-parse"]
    if short:
        cmd.append("--short")
    cmd.append("HEAD")
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return None


def _detect_git_origin_web_url(repo_root: Path) -> str | None:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return normalize_repo_web_url(proc.stdout.strip())
    return None


def _resolve_markdown_link_symbols(
    *,
    doc_path: Path,
    lines: Sequence[str],
    line_idx: int,
    label: str,
    title: str | None,
    resolved_target: Path,
    anchor_span: tuple[int, int] | None,
    sym_cache: dict[Path, SymbolIndex],
) -> tuple[str, ...]:
    explicit = _parse_explicit_symbols(title)
    if explicit:
        return tuple(dict.fromkeys(explicit))

    if not resolved_target.is_file() or not supports_symbol_indexing(resolved_target):
        return ()

    sym_index = load_file_symbols(resolved_target, sym_cache)
    if sym_index.parse_error is not None:
        return ()

    inferred: list[str] = []
    lbl_sym = _extract_label_symbol(label, resolved_target)
    if lbl_sym and lbl_sym in sym_index.symbols:
        spans = sym_index.symbols[lbl_sym]
        if anchor_span is None or any(_spans_overlap(anchor_span, sp) for sp in spans):
            inferred.append(lbl_sym)

    if not inferred:
        ctx_lines = _collect_list_context_lines(
            doc_path, lines, line_idx, resolved_target
        )
        for cand in _extract_backtick_candidate_symbols(ctx_lines, resolved_target):
            if cand in sym_index.symbols:
                spans = sym_index.symbols[cand]
                if anchor_span is None or any(
                    _spans_overlap(anchor_span, sp) for sp in spans
                ):
                    if cand not in inferred:
                        inferred.append(cand)

    return tuple(inferred)


def _find_json_key_value_line(
    raw_lines: Sequence[str], value: str, start_from: int
) -> tuple[int, int]:
    """Locate approximate 1-indexed line of `"path": "<value>"` in pretty-printed JSON."""
    needle = json.dumps(value, ensure_ascii=False)
    for idx in range(start_from, len(raw_lines)):
        if needle in raw_lines[idx]:
            return idx + 1, idx + 1
    for idx, line in enumerate(raw_lines):
        if needle in line:
            return idx + 1, idx + 1
    return 1, start_from


def _load_validated_wiki_config(
    repo_root: Path, config_path: Path | None = None
) -> WikiConfig:
    wiki_config, config_errors = load_wiki_config(repo_root, config_path)
    if config_errors:
        joined = "; ".join(
            f"{v.path}:{v.line} [{v.rule}] {v.message}" for v in config_errors
        )
        raise ValueError(f"Code Wiki configuration error: {joined}")
    return wiki_config


def build_wiki_xref(
    repo_root: Path, config_path: Path | None = None
) -> WikiXref:
    """Construct bidirectional Living-Doc <-> Source cross-reference graph."""
    root = repo_root.resolve()
    wiki_config = _load_validated_wiki_config(root, config_path)
    managed_resolved = {p.resolve() for p in wiki_config.targets}

    by_source: dict[str, list[DocReference]] = {}
    by_doc: dict[str, list[DocReference]] = {}
    intra_wiki_links: dict[str, list[str]] = {}
    sym_cache: dict[Path, SymbolIndex] = {}

    def _record_intra(src_doc: str, dst_doc: str) -> None:
        if src_doc == dst_doc:
            return
        bucket = intra_wiki_links.setdefault(src_doc, [])
        if dst_doc not in bucket:
            bucket.append(dst_doc)

    def _record_ref(ref: DocReference) -> None:
        by_doc.setdefault(ref.doc_path, []).append(ref)
        by_source.setdefault(ref.source_path, []).append(ref)

    for raw_target in wiki_config.targets:
        target = raw_target if raw_target.is_absolute() else (root / raw_target)
        if not target.is_file():
            continue
        doc_rel = _display_path(root, target)
        suffix = target.suffix.lower()

        if suffix == ".md":
            text = target.read_text(encoding="utf-8", errors="replace")
            lines = text.splitlines()
            active_fence_char: str | None = None
            active_fence_len = 0
            current_section = ""

            for idx, line in enumerate(lines):
                lineno = idx + 1
                fence_match = FENCE_RE.match(line)
                if fence_match:
                    marker, info = fence_match.group(1), fence_match.group(2).strip()
                    m_char, m_len = marker[0], len(marker)
                    if active_fence_char is None:
                        active_fence_char = m_char
                        active_fence_len = m_len
                    elif (
                        m_char == active_fence_char
                        and m_len >= active_fence_len
                        and not info
                    ):
                        active_fence_char = None
                        active_fence_len = 0
                    continue

                if active_fence_char is not None:
                    continue

                heading_match = _ATX_HEADING_RE.match(line)
                if heading_match:
                    current_section = heading_match.group(2).strip()

                for spec in _extract_markdown_link_specs(line):
                    dest = spec.destination.strip()
                    if (
                        not dest
                        or dest.startswith("#")
                        or dest.lower().startswith(IGNORED_SCHEMES)
                        or _URI_SCHEME_RE.match(dest)
                        or _sanitize_link_href(dest) is None
                    ):
                        continue

                    target_part, sep, anchor = dest.partition("#")
                    decoded_target = unquote(target_part)
                    if (
                        not decoded_target
                        or decoded_target.endswith(("/", "\\"))
                        or Path(decoded_target).is_absolute()
                    ):
                        continue

                    resolved = (target.parent / decoded_target).resolve()
                    if not _is_inside_repo(root, resolved) or not (
                        resolved.is_file() or not resolved.exists()
                    ):
                        continue

                    target_rel = _display_path(root, resolved)
                    if resolved in managed_resolved:
                        _record_intra(doc_rel, target_rel)
                        continue

                    start_line: int | None = None
                    end_line: int | None = None
                    anchor_span: tuple[int, int] | None = None
                    if sep and anchor:
                        anchor_decoded = unquote(anchor).strip()
                        m_line = LINE_ANCHOR_RE.match(anchor_decoded)
                        if m_line:
                            start_line = int(m_line.group(1))
                            end_line = (
                                int(m_line.group(2))
                                if m_line.group(2) is not None
                                else start_line
                            )
                            if 1 <= start_line <= end_line:
                                anchor_span = (start_line, end_line)
                            else:
                                start_line, end_line = None, None

                    symbols = _resolve_markdown_link_symbols(
                        doc_path=target,
                        lines=lines,
                        line_idx=idx,
                        label=spec.label,
                        title=spec.title,
                        resolved_target=resolved,
                        anchor_span=anchor_span,
                        sym_cache=sym_cache,
                    )
                    _record_ref(
                        DocReference(
                            doc_path=doc_rel,
                            section=current_section,
                            doc_line=lineno,
                            source_path=target_rel,
                            start_line=start_line,
                            end_line=end_line,
                            symbols=symbols,
                        )
                    )

        elif suffix == ".json":
            raw = target.read_text(encoding="utf-8", errors="replace")
            raw_lines = raw.splitlines()
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict):
                continue
            traces = data.get("traces")
            if not isinstance(traces, list):
                continue

            search_cursor = 0
            for trace_idx, trace in enumerate(traces):
                if not isinstance(trace, dict):
                    continue
                trace_id = trace.get("id", trace_idx + 1)
                trace_title = trace.get("title") or trace.get("name")
                if isinstance(trace_title, str) and trace_title.strip():
                    section = f"Trace {trace_id}: {trace_title.strip()}"
                else:
                    section = f"Trace {trace_id}"

                locations = trace.get("locations")
                if not isinstance(locations, list):
                    continue

                for loc in locations:
                    if not isinstance(loc, dict):
                        continue
                    loc_path = loc.get("path")
                    if not isinstance(loc_path, str) or not loc_path.strip():
                        continue
                    loc_path_clean = loc_path.strip()
                    if (
                        loc_path_clean.endswith(("/", "\\"))
                        or Path(loc_path_clean).is_absolute()
                    ):
                        continue
                    resolved = (root / loc_path_clean).resolve()
                    if not _is_inside_repo(root, resolved) or not (
                        resolved.is_file() or not resolved.exists()
                    ):
                        continue

                    target_rel = _display_path(root, resolved)
                    if resolved in managed_resolved:
                        _record_intra(doc_rel, target_rel)
                        continue

                    doc_line, search_cursor = _find_json_key_value_line(
                        raw_lines, loc_path_clean, search_cursor
                    )
                    line_no = loc.get("lineNumber")
                    valid_line = (
                        line_no
                        if (
                            isinstance(line_no, int)
                            and not isinstance(line_no, bool)
                            and line_no >= 1
                        )
                        else None
                    )
                    loc_symbol = loc.get("symbol")
                    symbols = (
                        (loc_symbol.strip(),)
                        if isinstance(loc_symbol, str) and loc_symbol.strip()
                        else ()
                    )
                    _record_ref(
                        DocReference(
                            doc_path=doc_rel,
                            section=section,
                            doc_line=doc_line,
                            source_path=target_rel,
                            start_line=valid_line,
                            end_line=valid_line,
                            symbols=symbols,
                        )
                    )

    return WikiXref(
        by_source=by_source,
        by_doc=by_doc,
        intra_wiki_links=intra_wiki_links,
    )


def _normalize_changed_file(repo_root: Path, raw_path: str) -> str | None:
    cleaned = raw_path.strip()
    if not cleaned:
        return None
    normalized_slashes = cleaned.replace("\\", "/")
    candidate = Path(normalized_slashes)
    resolved = (
        candidate.resolve()
        if candidate.is_absolute()
        else (repo_root / candidate).resolve()
    )
    try:
        return resolved.relative_to(repo_root).as_posix()
    except ValueError:
        return None


def analyze_impact(
    repo_root: Path,
    *,
    changed_files: Sequence[str],
    config_path: Path | None = None,
) -> list[DocReference]:
    """Return all managed document/codemap references impacted by `changed_files`."""
    root = repo_root.resolve()
    xref = build_wiki_xref(root, config_path=config_path)

    normalized: list[str] = []
    seen_paths: set[str] = set()
    for item in changed_files:
        rel = _normalize_changed_file(root, item)
        if rel and rel not in seen_paths:
            seen_paths.add(rel)
            normalized.append(rel)

    impacted: list[DocReference] = []
    for rel in normalized:
        impacted.extend(xref.by_source.get(rel, ()))

    impacted.sort(
        key=lambda r: (
            r.doc_path,
            r.doc_line,
            r.source_path,
            r.start_line if r.start_line is not None else 0,
        )
    )
    return impacted


def _git_rev_exists(repo_root: Path, rev: str) -> bool:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    return proc.returncode == 0


def _git_diff_names(repo_root: Path, range_spec: str) -> list[str] | None:
    if range_spec.lstrip().startswith("-"):
        return None
    proc = subprocess.run(
        [
            "git",
            "-C",
            str(repo_root),
            "diff",
            "--no-renames",
            "--name-only",
            "-z",
            range_spec,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    return [tok for tok in proc.stdout.split("\0") if tok]


def _resolve_git_range_files(repo_root: Path, git_range: str) -> list[str]:
    spec = git_range.strip()
    sep = ""
    base = ""
    head = ""
    if "..." in spec:
        base, sep, head = spec.partition("...")
    elif ".." in spec:
        base, sep, head = spec.partition("..")
    else:
        base, sep, head = spec, "..", "HEAD"

    base = base.strip()
    head = head.strip() or ("HEAD" if base else "")

    is_degenerate = (
        not spec
        or spec in ("..", "...")
        or not base
        or not head
        or spec.startswith("-")
        or base.startswith("-")
        or head.startswith("-")
        or bool(_ZERO_SHA_RE.match(base))
        or bool(_ZERO_SHA_RE.match(head))
    )

    if not is_degenerate:
        direct = _git_diff_names(repo_root, f"{base}{sep}{head}")
        if direct is not None:
            return direct

    if _git_rev_exists(repo_root, "HEAD~1"):
        print(
            f"⚠️ Code Wiki impact: git range {git_range!r} is degenerate or unreachable; falling back to HEAD~1..HEAD",
            file=sys.stderr,
        )
        fallback = _git_diff_names(repo_root, "HEAD~1..HEAD")
        return fallback or []

    print(
        f"⚠️ Code Wiki impact: git range {git_range!r} cannot be resolved and HEAD~1 is unavailable; reporting 0 impacted docs",
        file=sys.stderr,
    )
    return []


def _resolve_working_tree_or_last_commit_files(repo_root: Path) -> list[str]:
    changed: list[str] = []
    seen: set[str] = set()

    def _push(p: str) -> None:
        if p and p not in seen:
            seen.add(p)
            changed.append(p)

    status_proc = subprocess.run(
        ["git", "-C", str(repo_root), "status", "--porcelain", "-z", "-uall"],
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
                _push(entry[3:])
                if "R" in xy or "C" in xy:
                    idx += 1
                    if idx < len(entries) and entries[idx]:
                        _push(entries[idx])
            idx += 1

    if not changed and _git_rev_exists(repo_root, "HEAD~1"):
        for item in _git_diff_names(repo_root, "HEAD~1..HEAD") or []:
            _push(item)

    return changed


def _format_anchor(start_line: int | None, end_line: int | None) -> str:
    if start_line is None:
        return "-"
    if end_line is None or end_line == start_line:
        return f"#L{start_line}"
    return f"#L{start_line}-L{end_line}"


def _escape_md_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def _format_impact_report(
    changed_files: Sequence[str],
    impacts: Sequence[DocReference],
    *,
    fmt: str,
) -> str:
    impacted_docs = list(dict.fromkeys(r.doc_path for r in impacts))
    if fmt == "json":
        payload = {
            "changed_files": list(changed_files),
            "impacted_docs": impacted_docs,
            "impact_count": len(impacts),
            "impacts": [
                {
                    "doc_path": r.doc_path,
                    "section": r.section,
                    "doc_line": r.doc_line,
                    "source_path": r.source_path,
                    "start_line": r.start_line,
                    "end_line": r.end_line,
                    "symbols": list(r.symbols),
                }
                for r in impacts
            ],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    if fmt == "markdown":
        lines = ["### Code Wiki Reverse Impact Report", ""]
        if not impacts:
            lines.append(
                "✅ No managed Code Wiki documents are impacted by the inspected source changes."
            )
            return "\n".join(lines) + "\n"

        lines.append(
            f"⚠️ **{len(impacted_docs)}** managed Code Wiki file(s) reference **{len({r.source_path for r in impacts})}** modified source file(s) ({len(impacts)} anchor(s)):"
        )
        lines.append("")
        lines.append(
            "| Living Doc | Section | Doc Line | Referenced Source | Anchor | Symbols |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for r in impacts:
            sec = _escape_md_cell(r.section or "(root)")
            anchor = _format_anchor(r.start_line, r.end_line)
            syms = (
                _escape_md_cell(", ".join(f"`{s}`" for s in r.symbols))
                if r.symbols
                else "-"
            )
            lines.append(
                f"| `{_escape_md_cell(r.doc_path)}` | {sec} | L{r.doc_line} | `{_escape_md_cell(r.source_path)}` | `{anchor}` | {syms} |"
            )
        return "\n".join(lines) + "\n"

    # Default: text
    if not impacts:
        return "✅ Code Wiki reverse impact: 0 managed documents impacted.\n"

    out = [
        f"⚠️ Code Wiki reverse impact: {len(impacted_docs)} managed document(s) impacted ({len(impacts)} reference(s)):"
    ]
    for r in impacts:
        sec = f" [{r.section}]" if r.section else ""
        anchor = _format_anchor(r.start_line, r.end_line)
        anchor_str = "" if anchor == "-" else anchor
        sym_str = f" (symbols: {', '.join(r.symbols)})" if r.symbols else ""
        out.append(
            f"  - {r.doc_path}:{r.doc_line}{sec} -> {r.source_path}{anchor_str}{sym_str}"
        )
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------------------
# Safe Zero-XSS Markdown Renderer & HTML Portal Serialization
# ---------------------------------------------------------------------------


def _is_safe_decoded_href(candidate: str) -> bool:
    lower = candidate.lower()
    if lower.startswith(_ALLOWED_WEB_SCHEMES):
        return True
    if candidate.startswith("#"):
        return True
    if candidate.startswith("//") or _URI_SCHEME_RE.match(candidate):
        return False
    first_delim = len(candidate)
    for ch in ("/", "#", "?"):
        pos = candidate.find(ch)
        if pos != -1 and pos < first_delim:
            first_delim = pos
    if ":" in candidate[:first_delim]:
        return False
    return True


def _sanitize_link_href(raw_dest: str) -> str | None:
    """Allow only http://, https://, mailto:, #fragment, or safe relative paths."""
    cleaned = _CTRL_CHARS_RE.sub("", raw_dest).strip()
    if not cleaned:
        return None
    if not _is_safe_decoded_href(cleaned):
        return None
    decoded_entities = _CTRL_CHARS_RE.sub("", html.unescape(cleaned)).strip()
    if not decoded_entities or not _is_safe_decoded_href(decoded_entities):
        return None
    decoded_pct = _CTRL_CHARS_RE.sub("", unquote(decoded_entities)).strip()
    if not decoded_pct or not _is_safe_decoded_href(decoded_pct):
        return None
    return cleaned


def _slugify_heading(text: str, seen: dict[str, int]) -> str:
    raw = re.sub(r"`+", "", text).strip().lower()
    slug = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", raw, flags=re.UNICODE).strip("-_")
    if not slug:
        slug = "section"
    count = seen.get(slug, 0)
    seen[slug] = count + 1
    return slug if count == 0 else f"{slug}-{count + 1}"


def _style_escaped_prose(escaped_text: str) -> str:
    """Apply bold/italic/strikethrough to ALREADY html.escape()'d text."""
    styled = re.sub(
        r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<strong>\1</strong>", escaped_text
    )
    styled = re.sub(r"~~(?=\S)(.+?)(?<=\S)~~", r"<del>\1</del>", styled)
    styled = re.sub(
        r"(?<![A-Za-z0-9_*])\*(?=\S)([^*]+?)(?<=\S)\*(?![A-Za-z0-9_*])",
        r"<em>\1</em>",
        styled,
    )
    return styled


def _render_label_inline(label: str) -> str:
    """Safely render a Markdown link label (inline code + bold/italic, strictly escaped)."""
    out: list[str] = []
    n = len(label)
    idx = 0
    plain_start = 0
    while idx < n:
        if label[idx] == "`":
            run_end = idx
            while run_end < n and label[run_end] == "`":
                run_end += 1
            ticks = label[idx:run_end]
            close_pos = label.find(ticks, run_end)
            if close_pos != -1:
                if idx > plain_start:
                    out.append(
                        _style_escaped_prose(
                            html.escape(label[plain_start:idx], quote=True)
                        )
                    )
                code_inner = label[run_end:close_pos]
                out.append(
                    f'<code class="cw-inline-code">{html.escape(code_inner, quote=True)}</code>'
                )
                idx = close_pos + len(ticks)
                plain_start = idx
                continue
            idx = run_end
            continue
        idx += 1
    if plain_start < n:
        out.append(_style_escaped_prose(html.escape(label[plain_start:], quote=True)))
    return "".join(out)


@dataclass
class _MarkdownRenderContext:
    repo_root: Path
    doc_file: Path
    managed_resolved: frozenset[Path]
    sym_cache: dict[Path, SymbolIndex]
    lines: Sequence[str]
    mermaid_blocks: dict[str, str]
    doc_slug_prefix: str
    mermaid_counter: int = 0


def _scan_inline_tokens(
    line: str,
) -> list[tuple[str, str, str | None, str | None, bool]]:
    """Tokenize `line` into ('text'|'code'|'link', text_or_label, dest, title, is_image)."""
    tokens: list[tuple[str, str, str | None, str | None, bool]] = []
    n = len(line)
    idx = 0
    plain_start = 0

    while idx < n:
        ch = line[idx]
        if ch == "`":
            run_end = idx
            while run_end < n and line[run_end] == "`":
                run_end += 1
            ticks = line[idx:run_end]
            close_pos = line.find(ticks, run_end)
            if close_pos != -1:
                if idx > plain_start:
                    tokens.append(("text", line[plain_start:idx], None, None, False))
                tokens.append(("code", line[run_end:close_pos], None, None, False))
                idx = close_pos + len(ticks)
                plain_start = idx
                continue
            idx = run_end
            continue

        is_bang_open = ch == "!" and idx + 1 < n and line[idx + 1] == "["
        if ch == "[" or is_bang_open:
            if idx > 0 and line[idx - 1] == "\\":
                idx += 1
                continue
            open_bracket = idx + 1 if is_bang_open else idx
            pos = open_bracket + 1
            label_start = pos
            depth = 1
            label_end = -1
            while pos < n and depth > 0:
                c = line[pos]
                if c == "`":
                    r_end = pos
                    while r_end < n and line[r_end] == "`":
                        r_end += 1
                    tks = line[pos:r_end]
                    c_pos = line.find(tks, r_end)
                    pos = (c_pos + len(tks)) if c_pos != -1 else r_end
                    continue
                if c == "\\" and pos + 1 < n:
                    pos += 2
                    continue
                if c == "[":
                    depth += 1
                elif c == "]":
                    depth -= 1
                    if depth == 0:
                        label_end = pos
                        pos += 1
                        break
                pos += 1

            if depth == 0 and pos < n and line[pos] == "(":
                label = line[label_start:label_end]
                pos += 1
                while pos < n and line[pos].isspace():
                    pos += 1
                dest: str | None = None
                title: str | None = None
                valid_dest = True
                if pos < n and line[pos] == "<":
                    pos += 1
                    d_chars: list[str] = []
                    closed_angle = False
                    while pos < n:
                        if line[pos] == "\\" and pos + 1 < n:
                            d_chars.append(line[pos + 1])
                            pos += 2
                            continue
                        if line[pos] == ">":
                            closed_angle = True
                            pos += 1
                            break
                        d_chars.append(line[pos])
                        pos += 1
                    if closed_angle:
                        dest = "".join(d_chars).strip()
                    else:
                        valid_dest = False
                elif pos < n:
                    d_start = pos
                    p_depth = 0
                    while pos < n:
                        c = line[pos]
                        if c == "\\" and pos + 1 < n:
                            pos += 2
                            continue
                        if c == "(":
                            p_depth += 1
                        elif c == ")":
                            if p_depth == 0:
                                break
                            p_depth -= 1
                        elif c.isspace() and p_depth == 0:
                            break
                        pos += 1
                    dest = line[d_start:pos].strip()
                else:
                    valid_dest = False

                if valid_dest:
                    while pos < n and line[pos].isspace():
                        pos += 1
                    if pos < n and line[pos] in ('"', "'"):
                        q_ch = line[pos]
                        pos += 1
                        t_chars: list[str] = []
                        closed_q = False
                        while pos < n:
                            if line[pos] == "\\" and pos + 1 < n:
                                t_chars.append(line[pos + 1])
                                pos += 2
                                continue
                            if line[pos] == q_ch:
                                closed_q = True
                                pos += 1
                                break
                            t_chars.append(line[pos])
                            pos += 1
                        if closed_q:
                            title = "".join(t_chars)
                            while pos < n and line[pos].isspace():
                                pos += 1
                        else:
                            valid_dest = False

                if valid_dest and dest is not None and pos < n and line[pos] == ")":
                    pos += 1
                    if idx > plain_start:
                        tokens.append(("text", line[plain_start:idx], None, None, False))
                    tokens.append(("link", label, dest, title, is_bang_open))
                    idx = pos
                    plain_start = idx
                    continue

        idx += 1

    if plain_start < n:
        tokens.append(("text", line[plain_start:], None, None, False))
    return tokens


def _render_safe_link(
    ctx: _MarkdownRenderContext,
    *,
    line_idx: int,
    label: str,
    dest: str,
    title: str | None,
    is_image: bool,
) -> str:
    rendered_label = _render_label_inline(label or dest)
    safe_href = _sanitize_link_href(dest)
    if safe_href is None:
        return (
            f'<span class="cw-blocked-link" title="Blocked unsafe URL scheme">'
            f"{rendered_label}</span>"
        )

    if is_image:
        # Never render raw external/untrusted <img> tags that could trigger onerror or tracking beacons;
        # render a clean, safe link pill instead.
        esc_href = html.escape(safe_href, quote=True)
        return (
            f'<a class="cw-ext-link" href="{esc_href}" target="_blank" '
            f'rel="noopener noreferrer">[Image: {rendered_label}]</a>'
        )

    lower = safe_href.lower()
    if lower.startswith(_ALLOWED_WEB_SCHEMES):
        esc_href = html.escape(safe_href, quote=True)
        return (
            f'<a class="cw-ext-link" href="{esc_href}" target="_blank" '
            f'rel="noopener noreferrer">{rendered_label}</a>'
        )

    if safe_href.startswith("#"):
        esc_href = html.escape(safe_href, quote=True)
        return f'<a class="cw-anchor-link" href="{esc_href}">{rendered_label}</a>'

    # Repo-relative link resolution
    target_part, sep, anchor = safe_href.partition("#")
    decoded_target = unquote(target_part)
    if decoded_target and not Path(decoded_target).is_absolute():
        resolved = (ctx.doc_file.parent / decoded_target).resolve()
        if _is_inside_repo(ctx.repo_root, resolved) and resolved.is_file():
            target_rel = _display_path(ctx.repo_root, resolved)
            esc_target_rel = html.escape(target_rel, quote=True)
            anchor_decoded = unquote(anchor).strip() if sep else ""

            if resolved in ctx.managed_resolved:
                esc_anchor = html.escape(anchor_decoded, quote=True)
                return (
                    f'<a class="cw-wiki-link" href="#wiki:{esc_target_rel}" '
                    f'data-wiki-target="{esc_target_rel}" '
                    f'data-wiki-anchor="{esc_anchor}">{rendered_label}</a>'
                )

            start_line: int | None = None
            end_line: int | None = None
            anchor_span: tuple[int, int] | None = None
            if anchor_decoded:
                m_line = LINE_ANCHOR_RE.match(anchor_decoded)
                if m_line:
                    s_ln = int(m_line.group(1))
                    e_ln = int(m_line.group(2)) if m_line.group(2) is not None else s_ln
                    if 1 <= s_ln <= e_ln:
                        start_line, end_line = s_ln, e_ln
                        anchor_span = (s_ln, e_ln)

            syms = _resolve_markdown_link_symbols(
                doc_path=ctx.doc_file,
                lines=ctx.lines,
                line_idx=line_idx,
                label=label,
                title=title,
                resolved_target=resolved,
                anchor_span=anchor_span,
                sym_cache=ctx.sym_cache,
            )
            badge = (
                _format_anchor(start_line, end_line)
                if start_line is not None
                else "SRC"
            )
            esc_sym = html.escape(syms[0] if syms else "", quote=True)
            s_attr = str(start_line) if start_line is not None else ""
            e_attr = str(end_line) if end_line is not None else ""
            return (
                f'<a class="cw-source-link" href="#source:{esc_target_rel}" '
                f'data-source-path="{esc_target_rel}" '
                f'data-start-line="{s_attr}" '
                f'data-end-line="{e_attr}" '
                f'data-symbol="{esc_sym}">'
                f"{rendered_label}"
                f'<span class="cw-line-badge">{html.escape(badge, quote=True)}</span>'
                f"</a>"
            )

    esc_href = html.escape(safe_href, quote=True)
    return f'<a class="cw-rel-link" href="{esc_href}">{rendered_label}</a>'


def _render_inline_markdown(
    ctx: _MarkdownRenderContext, line: str, line_idx: int
) -> str:
    parts: list[str] = []
    for kind, text_val, dest, title, is_img in _scan_inline_tokens(line):
        if kind == "text":
            parts.append(_style_escaped_prose(html.escape(text_val, quote=True)))
        elif kind == "code":
            parts.append(
                f'<code class="cw-inline-code">{html.escape(text_val, quote=True)}</code>'
            )
        elif kind == "link" and dest is not None:
            parts.append(
                _render_safe_link(
                    ctx,
                    line_idx=line_idx,
                    label=text_val,
                    dest=dest,
                    title=title,
                    is_image=is_img,
                )
            )
    return "".join(parts)


def _split_md_table_row(line: str) -> list[str]:
    """Split a Markdown table row on unescaped `|` outside backtick spans."""
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|") and not stripped.endswith("\\|"):
        stripped = stripped[:-1]

    cells: list[str] = []
    cur: list[str] = []
    n = len(stripped)
    idx = 0
    while idx < n:
        ch = stripped[idx]
        if ch == "\\" and idx + 1 < n:
            if stripped[idx + 1] == "|":
                cur.append("|")
                idx += 2
                continue
            cur.append(ch)
            cur.append(stripped[idx + 1])
            idx += 2
            continue
        if ch == "`":
            r_end = idx
            while r_end < n and stripped[r_end] == "`":
                r_end += 1
            ticks = stripped[idx:r_end]
            close_pos = stripped.find(ticks, r_end)
            if close_pos != -1:
                cur.append(stripped[idx : close_pos + len(ticks)])
                idx = close_pos + len(ticks)
                continue
        if ch == "|":
            cells.append("".join(cur).strip())
            cur = []
            idx += 1
            continue
        cur.append(ch)
        idx += 1
    cells.append("".join(cur).strip())
    return cells


def _is_md_table_separator(line: str) -> list[str] | None:
    if "|" not in line:
        return None
    cells = _split_md_table_row(line)
    if not cells:
        return None
    alignments: list[str] = []
    for cell in cells:
        c = cell.strip()
        if not _TABLE_SEP_CELL_RE.match(c):
            return None
        if c.startswith(":") and c.endswith(":"):
            alignments.append("center")
        elif c.endswith(":"):
            alignments.append("right")
        else:
            alignments.append("left")
    return alignments


def _render_mermaid_card_html(mermaid_id: str, code: str) -> str:
    esc_id = html.escape(mermaid_id, quote=True)
    esc_code = html.escape(code, quote=True)
    return (
        f'<div class="cw-mermaid-card" data-mermaid-id="{esc_id}" data-zoom="1">'
        f'<div class="cw-mermaid-toolbar">'
        f'<span class="cw-mermaid-label">Mermaid Diagram</span>'
        f'<div class="cw-mermaid-actions">'
        f'<button type="button" class="cw-btn-sm" data-mmd-action="zoom-out" title="Zoom Out">&minus;</button>'
        f'<button type="button" class="cw-btn-sm" data-mmd-action="zoom-reset" title="Reset Zoom">100%</button>'
        f'<button type="button" class="cw-btn-sm" data-mmd-action="zoom-in" title="Zoom In">+</button>'
        f'<button type="button" class="cw-btn-sm" data-mmd-action="toggle-source">View Source</button>'
        f"</div>"
        f"</div>"
        f'<div class="cw-mermaid-stage">'
        f'<div class="cw-mermaid-canvas" id="canvas-{esc_id}"></div>'
        f'<div class="cw-mermaid-fallback" id="fallback-{esc_id}" hidden>'
        f'<div class="cw-offline-note">Offline mode &mdash; showing Mermaid source</div>'
        f'<pre class="cw-mermaid-source"><code>{esc_code}</code></pre>'
        f"</div>"
        f"</div>"
        f'<pre class="cw-mermaid-raw" id="raw-{esc_id}" hidden><code>{esc_code}</code></pre>'
        f"</div>"
    )


def _render_markdown_document(
    repo_root: Path,
    doc_file: Path,
    *,
    managed_resolved: frozenset[Path],
    sym_cache: dict[Path, SymbolIndex],
    mermaid_blocks: dict[str, str],
) -> tuple[str, list[dict[str, object]], str | None, str | None]:
    """Render a managed Markdown file into strictly sanitized HTML + TOC metadata."""
    text = doc_file.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    doc_rel = _display_path(repo_root, doc_file)
    slug_prefix = re.sub(r"[^A-Za-z0-9]+", "-", doc_rel).strip("-").lower() or "doc"

    ctx = _MarkdownRenderContext(
        repo_root=repo_root,
        doc_file=doc_file,
        managed_resolved=managed_resolved,
        sym_cache=sym_cache,
        lines=lines,
        mermaid_blocks=mermaid_blocks,
        doc_slug_prefix=slug_prefix,
    )

    headings: list[dict[str, object]] = []
    seen_slugs: dict[str, int] = {}
    baseline_sha: str | None = None
    baseline_date: str | None = None
    html_blocks: list[str] = []

    n = len(lines)
    idx = 0
    while idx < n:
        line = lines[idx]

        if not line.strip():
            idx += 1
            continue

        # 1. Fenced code block / Mermaid block
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker, info = fence_match.group(1), fence_match.group(2).strip()
            f_char, f_len = marker[0], len(marker)
            lang = info.split()[0] if info else ""
            body_lines: list[str] = []
            idx += 1
            while idx < n:
                close_m = FENCE_RE.match(lines[idx])
                if (
                    close_m
                    and close_m.group(1)[0] == f_char
                    and len(close_m.group(1)) >= f_len
                    and not close_m.group(2).strip()
                ):
                    idx += 1
                    break
                body_lines.append(lines[idx])
                idx += 1
            code_body = "\n".join(body_lines)
            if lang.lower() == "mermaid":
                ctx.mermaid_counter += 1
                m_id = f"{slug_prefix}-mmd-{ctx.mermaid_counter}"
                mermaid_blocks[m_id] = code_body
                html_blocks.append(_render_mermaid_card_html(m_id, code_body))
            else:
                esc_lang = html.escape(lang or "text", quote=True)
                esc_body = html.escape(code_body, quote=True)
                lang_header = (
                    f'<div class="cw-code-header">{html.escape(lang, quote=True)}</div>'
                    if lang
                    else ""
                )
                html_blocks.append(
                    f'<div class="cw-code-card">{lang_header}'
                    f'<pre class="cw-code-block"><code data-lang="{esc_lang}">{esc_body}</code></pre>'
                    f"</div>"
                )
            continue

        # Check baseline metadata outside fences
        b_match = BASELINE_RE.search(line)
        if b_match and baseline_sha is None:
            baseline_sha = b_match.group(1) or b_match.group(3)
            baseline_date = b_match.group(2) or b_match.group(4)

        # 2. ATX Heading
        h_match = _ATX_HEADING_RE.match(line)
        if h_match:
            level = len(h_match.group(1))
            raw_heading = h_match.group(2).strip()
            slug = _slugify_heading(raw_heading, seen_slugs)
            headings.append(
                {
                    "level": level,
                    "text": raw_heading,
                    "slug": slug,
                    "line": idx + 1,
                }
            )
            rendered_h = _render_inline_markdown(ctx, raw_heading, idx)
            esc_slug = html.escape(slug, quote=True)
            html_blocks.append(
                f'<h{level} id="{esc_slug}" class="cw-heading cw-h{level}">'
                f"{rendered_h}</h{level}>"
            )
            idx += 1
            continue

        # 3. Horizontal rule
        if _HR_RE.match(line):
            html_blocks.append('<hr class="cw-hr">')
            idx += 1
            continue

        # 4. Blockquote
        if line.lstrip().startswith(">"):
            bq_lines: list[tuple[int, str]] = []
            has_baseline = False
            while idx < n and lines[idx].lstrip().startswith(">"):
                raw_bq = lines[idx]
                bm = BASELINE_RE.search(raw_bq)
                if bm:
                    has_baseline = True
                    if baseline_sha is None:
                        baseline_sha = bm.group(1) or bm.group(3)
                        baseline_date = bm.group(2) or bm.group(4)
                stripped_bq = re.sub(r"^\s*>\s?", "", raw_bq)
                bq_lines.append((idx, stripped_bq))
                idx += 1
            bq_cls = (
                "cw-blockquote cw-baseline-callout"
                if has_baseline
                else "cw-blockquote"
            )
            rendered_bq = "<br>".join(
                _render_inline_markdown(ctx, text_ln, ln_i)
                for ln_i, text_ln in bq_lines
                if text_ln.strip()
            )
            html_blocks.append(f'<blockquote class="{bq_cls}">{rendered_bq}</blockquote>')
            continue

        # 5. Pipe table
        if "|" in line and idx + 1 < n:
            alignments = _is_md_table_separator(lines[idx + 1])
            if alignments is not None:
                header_cells = _split_md_table_row(line)
                col_count = len(alignments)
                th_parts: list[str] = []
                for c_idx in range(col_count):
                    cell_txt = header_cells[c_idx] if c_idx < len(header_cells) else ""
                    align = alignments[c_idx]
                    th_parts.append(
                        f'<th style="text-align:{align}">'
                        f"{_render_inline_markdown(ctx, cell_txt, idx)}</th>"
                    )
                idx += 2
                tbody_rows: list[str] = []
                while idx < n and lines[idx].strip() and "|" in lines[idx]:
                    if FENCE_RE.match(lines[idx]) or _ATX_HEADING_RE.match(lines[idx]):
                        break
                    row_cells = _split_md_table_row(lines[idx])
                    td_parts: list[str] = []
                    for c_idx in range(col_count):
                        cell_txt = row_cells[c_idx] if c_idx < len(row_cells) else ""
                        align = alignments[c_idx]
                        td_parts.append(
                            f'<td style="text-align:{align}">'
                            f"{_render_inline_markdown(ctx, cell_txt, idx)}</td>"
                        )
                    tbody_rows.append(f"<tr>{''.join(td_parts)}</tr>")
                    idx += 1
                html_blocks.append(
                    f'<div class="cw-table-wrap"><table class="cw-table">'
                    f"<thead><tr>{''.join(th_parts)}</tr></thead>"
                    f"<tbody>{''.join(tbody_rows)}</tbody>"
                    f"</table></div>"
                )
                continue

        # 6. Unordered / Ordered Lists (supports nested indentation)
        ul_m = _UL_ITEM_RE.match(line)
        ol_m = _OL_ITEM_RE.match(line)
        if ul_m or ol_m:
            list_entries: list[tuple[int, str, int, str]] = []
            while idx < n:
                cur = lines[idx]
                if not cur.strip():
                    break
                if FENCE_RE.match(cur) or _ATX_HEADING_RE.match(cur) or _HR_RE.match(cur):
                    break
                u_m = _UL_ITEM_RE.match(cur)
                o_m = _OL_ITEM_RE.match(cur)
                if u_m:
                    indent = len(u_m.group(1).expandtabs(4))
                    list_entries.append((indent, "ul", idx, u_m.group(3)))
                    idx += 1
                elif o_m:
                    indent = len(o_m.group(1).expandtabs(4))
                    list_entries.append((indent, "ol", idx, o_m.group(3)))
                    idx += 1
                elif list_entries and (cur.startswith("  ") or cur.startswith("\t")):
                    prev_indent, prev_tag, prev_ln, prev_txt = list_entries[-1]
                    list_entries[-1] = (
                        prev_indent,
                        prev_tag,
                        prev_ln,
                        f"{prev_txt} {cur.strip()}",
                    )
                    idx += 1
                else:
                    break

            list_html: list[str] = []
            stack: list[tuple[int, str]] = []
            for indent, tag, ln_i, item_text in list_entries:
                rendered_item = _render_inline_markdown(ctx, item_text, ln_i)
                if not stack:
                    stack.append((indent, tag))
                    list_html.append(f'<{tag} class="cw-list"><li>{rendered_item}')
                elif indent > stack[-1][0]:
                    stack.append((indent, tag))
                    list_html.append(f'<{tag} class="cw-list"><li>{rendered_item}')
                else:
                    while len(stack) > 1 and indent < stack[-1][0]:
                        _, closed_tag = stack.pop()
                        list_html.append(f"</li></{closed_tag}>")
                    if stack[-1][1] != tag:
                        curr_indent, closed_tag = stack.pop()
                        list_html.append(f"</li></{closed_tag}>")
                        stack.append((curr_indent, tag))
                        list_html.append(f'<{tag} class="cw-list"><li>{rendered_item}')
                    else:
                        list_html.append(f"</li><li>{rendered_item}")
            while stack:
                _, closed_tag = stack.pop()
                list_html.append(f"</li></{closed_tag}>")
            html_blocks.append("".join(list_html))
            continue

        # 7. Paragraph
        para_parts: list[str] = []
        while idx < n:
            cur = lines[idx]
            if (
                not cur.strip()
                or FENCE_RE.match(cur)
                or _ATX_HEADING_RE.match(cur)
                or _HR_RE.match(cur)
                or cur.lstrip().startswith(">")
                or _UL_ITEM_RE.match(cur)
                or _OL_ITEM_RE.match(cur)
            ):
                break
            if "|" in cur and idx + 1 < n and _is_md_table_separator(lines[idx + 1]) is not None:
                break
            bm = BASELINE_RE.search(cur)
            if bm and baseline_sha is None:
                baseline_sha = bm.group(1) or bm.group(3)
                baseline_date = bm.group(2) or bm.group(4)
            para_parts.append(_render_inline_markdown(ctx, cur.strip(), idx))
            idx += 1
        if para_parts:
            html_blocks.append(f"<p>{' '.join(para_parts)}</p>")

    return "\n".join(html_blocks), headings, baseline_sha, baseline_date


def _collect_embedded_snippets(
    repo_root: Path, xref: WikiXref, *, context_lines: int = 3
) -> dict[str, dict[str, object]]:
    """Extract ONLY referenced `#L<start>-L<end>` source snippets (±3 context lines)."""
    snippets: dict[str, dict[str, object]] = {}
    file_cache: dict[str, list[str]] = {}

    for src_rel, refs in sorted(xref.by_source.items()):
        src_file = (repo_root / src_rel).resolve()
        if not _is_inside_repo(repo_root, src_file) or not src_file.is_file():
            continue

        for ref in refs:
            if ref.start_line is None:
                continue
            s_ln = ref.start_line
            e_ln = ref.end_line if ref.end_line is not None else s_ln
            key = f"{src_rel}#L{s_ln}-L{e_ln}"
            if key in snippets:
                continue

            if src_rel not in file_cache:
                file_cache[src_rel] = src_file.read_text(
                    encoding="utf-8", errors="replace"
                ).splitlines()
            src_lines = file_cache[src_rel]
            if not src_lines or s_ln > len(src_lines):
                continue

            ctx_start = max(1, s_ln - context_lines)
            ctx_end = min(len(src_lines), e_ln + context_lines)
            snippets[key] = {
                "key": key,
                "source_path": src_rel,
                "anchor_start": s_ln,
                "anchor_end": e_ln,
                "context_start": ctx_start,
                "context_end": ctx_end,
                "lines": [
                    {
                        "no": ln,
                        "text": src_lines[ln - 1],
                        "highlighted": s_ln <= ln <= e_ln,
                    }
                    for ln in range(ctx_start, ctx_end + 1)
                ],
            }

    return snippets


def _serialize_json_for_script_tag(payload: dict[str, object]) -> str:
    """Serialize `payload` to valid JSON safe for `<script type="application/json">`.

    Escapes every `</` as `<\\/` (preventing `</script>` breakout while remaining
    100% valid RFC 8259 JSON) and encodes other `<` as `\\u003c` so raw HTML tags
    like `<img` or `<!--` never appear unescaped in the exported HTML file.
    """
    raw = json.dumps(payload, ensure_ascii=False)
    escaped_close = raw.replace("</", r"<\/")
    escaped_all = re.sub(r"<(?!\\/)", r"\\u003c", escaped_close)
    return escaped_all.replace("\u2028", r"\u2028").replace("\u2029", r"\u2029")


def _build_mermaid_script_block(mermaid_js: str | None, *, no_cdn: bool) -> str:
    """Build either an inline local Mermaid bundle, a CDN loader tag, or empty string."""
    if mermaid_js is not None:
        cleaned = mermaid_js.strip()
        if cleaned:
            lower = cleaned.lower()
            if lower.startswith(("http://", "https://")):
                if no_cdn:
                    return ""
                esc_url = html.escape(cleaned, quote=True)
                return (
                    f'<script id="cw-mermaid-loader" src="{esc_url}" '
                    f'defer data-cw-mermaid="cdn"></script>'
                )
            bundle_path = Path(cleaned)
            if not bundle_path.is_file():
                raise FileNotFoundError(
                    f"Local Mermaid JS bundle not found: {cleaned}"
                )
            js_source = bundle_path.read_text(encoding="utf-8")
            safe_inline_js = re.sub(
                r"</(script)", r"<\\/\1", js_source, flags=re.IGNORECASE
            )
            return (
                '<script id="cw-mermaid-inline" data-cw-mermaid="inline">\n'
                f"{safe_inline_js}\n"
                "</script>"
            )

    if no_cdn:
        return ""

    esc_default = html.escape(DEFAULT_MERMAID_CDN_URL, quote=True)
    return (
        f'<script id="cw-mermaid-loader" src="{esc_default}" '
        f'defer data-cw-mermaid="cdn"></script>'
    )


_PORTAL_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>__PORTAL_TITLE_ESCAPED__ &mdash; Code Wiki</title>
  <style>
    :root, [data-theme="dark"] {
      --bg-app: #0b0f17;
      --bg-panel: #111827;
      --bg-elevated: #1a2234;
      --bg-hover: #232f46;
      --bg-code: #0d1320;
      --bg-highlight: rgba(56, 189, 248, 0.16);
      --border: #243047;
      --border-strong: #334566;
      --text-primary: #e5edf8;
      --text-secondary: #9fb0ca;
      --text-muted: #6e81a0;
      --accent: #38bdf8;
      --accent-soft: rgba(56, 189, 248, 0.14);
      --accent-strong: #0ea5e9;
      --badge-core-bg: rgba(52, 211, 153, 0.15);
      --badge-core-fg: #34d399;
      --badge-sym-bg: rgba(167, 139, 250, 0.16);
      --badge-sym-fg: #c4b5fd;
      --warn-bg: rgba(251, 191, 36, 0.12);
      --warn-fg: #fbbf24;
      --shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    }
    [data-theme="light"] {
      --bg-app: #f4f7fb;
      --bg-panel: #ffffff;
      --bg-elevated: #eef3f9;
      --bg-hover: #e2ebf5;
      --bg-code: #f6f8fb;
      --bg-highlight: rgba(2, 132, 199, 0.13);
      --border: #d8e1ee;
      --border-strong: #b9c8dd;
      --text-primary: #0f172a;
      --text-secondary: #334155;
      --text-muted: #64748b;
      --accent: #0284c7;
      --accent-soft: rgba(2, 132, 199, 0.11);
      --accent-strong: #0369a1;
      --badge-core-bg: rgba(5, 150, 105, 0.12);
      --badge-core-fg: #059669;
      --badge-sym-bg: rgba(109, 40, 217, 0.11);
      --badge-sym-fg: #6d28d9;
      --warn-bg: rgba(217, 119, 6, 0.11);
      --warn-fg: #b45309;
      --shadow: 0 6px 20px rgba(15, 23, 42, 0.07);
    }
    * { box-sizing: border-box; }
    html, body {
      margin: 0;
      padding: 0;
      height: 100%;
      background: var(--bg-app);
      color: var(--text-primary);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans SC", "PingFang SC", sans-serif;
      font-size: 14px;
      line-height: 1.6;
    }
    code, pre, .cw-mono {
      font-family: "JetBrains Mono", "SFMono-Regular", Consolas, "Liberation Mono", Menlo, monospace;
    }
    .cw-shell {
      display: grid;
      grid-template-columns: 290px minmax(0, 1fr) 340px;
      height: 100vh;
      overflow: hidden;
    }
    @media (max-width: 1180px) {
      .cw-shell {
        grid-template-columns: 250px minmax(0, 1fr) 290px;
      }
    }
    @media (max-width: 920px) {
      .cw-shell {
        display: flex;
        flex-direction: column;
        height: auto;
        min-height: 100vh;
        overflow: visible;
      }
      .cw-sidebar, .cw-reader, .cw-inspector {
        height: auto !important;
        max-height: none !important;
        border-right: none !important;
        border-left: none !important;
        border-bottom: 1px solid var(--border);
      }
    }
    /* Left Sidebar */
    .cw-sidebar {
      background: var(--bg-panel);
      border-right: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      height: 100vh;
      overflow: hidden;
    }
    .cw-brand {
      padding: 16px;
      border-bottom: 1px solid var(--border);
    }
    .cw-brand-top {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
    }
    .cw-brand-title {
      margin: 0;
      font-size: 16px;
      font-weight: 700;
      letter-spacing: -0.01em;
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
    }
    .cw-theme-btn {
      background: var(--bg-elevated);
      color: var(--text-primary);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 4px 9px;
      cursor: pointer;
      font-size: 12px;
      font-weight: 600;
    }
    .cw-theme-btn:hover { background: var(--bg-hover); }
    .cw-meta-row {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      margin-top: 8px;
      font-size: 11.5px;
      color: var(--text-muted);
    }
    .cw-pill {
      display: inline-flex;
      align-items: center;
      gap: 4px;
      padding: 2px 7px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 600;
      background: var(--bg-elevated);
      color: var(--text-secondary);
      border: 1px solid var(--border);
    }
    .cw-pill-core {
      background: var(--badge-core-bg);
      color: var(--badge-core-fg);
      border-color: transparent;
    }
    .cw-pill-sym {
      background: var(--badge-sym-bg);
      color: var(--badge-sym-fg);
      border-color: transparent;
    }
    .cw-search-box {
      padding: 12px 14px;
      border-bottom: 1px solid var(--border);
    }
    .cw-search-input {
      width: 100%;
      padding: 7px 10px;
      border-radius: 7px;
      border: 1px solid var(--border);
      background: var(--bg-elevated);
      color: var(--text-primary);
      font-size: 13px;
      outline: none;
    }
    .cw-search-input:focus {
      border-color: var(--accent);
      box-shadow: 0 0 0 2px var(--accent-soft);
    }
    .cw-tabs {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 4px;
      padding: 8px 10px;
      border-bottom: 1px solid var(--border);
      background: var(--bg-panel);
    }
    .cw-tab-btn {
      background: transparent;
      color: var(--text-secondary);
      border: 1px solid transparent;
      border-radius: 6px;
      padding: 6px 4px;
      font-size: 11.5px;
      font-weight: 600;
      cursor: pointer;
      text-align: center;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }
    .cw-tab-btn:hover { background: var(--bg-elevated); }
    .cw-tab-btn.active {
      background: var(--accent-soft);
      color: var(--accent);
      border-color: var(--accent);
    }
    .cw-nav-list {
      flex: 1;
      overflow-y: auto;
      padding: 10px;
    }
    .cw-nav-item {
      display: block;
      width: 100%;
      text-align: left;
      background: transparent;
      color: var(--text-primary);
      border: 1px solid transparent;
      border-radius: 8px;
      padding: 8px 10px;
      margin-bottom: 4px;
      cursor: pointer;
      transition: background 0.12s ease;
    }
    .cw-nav-item:hover { background: var(--bg-elevated); }
    .cw-nav-item.active {
      background: var(--accent-soft);
      border-color: var(--accent);
    }
    .cw-nav-item-title {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 6px;
      font-weight: 600;
      font-size: 13px;
    }
    .cw-nav-item-sub {
      font-size: 11.5px;
      color: var(--text-muted);
      overflow: hidden;
      text-overflow: ellipsis;
      white-space: nowrap;
      margin-top: 2px;
    }
    /* Center Reader */
    .cw-reader {
      height: 100vh;
      overflow-y: auto;
      background: var(--bg-app);
      display: flex;
      flex-direction: column;
    }
    .cw-reader-header {
      position: sticky;
      top: 0;
      z-index: 10;
      background: var(--bg-panel);
      border-bottom: 1px solid var(--border);
      padding: 14px 28px;
    }
    .cw-reader-path {
      font-size: 12px;
      color: var(--text-muted);
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
    }
    .cw-toc-bar {
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 8px;
    }
    .cw-toc-chip {
      font-size: 11.5px;
      color: var(--text-secondary);
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 2px 9px;
      text-decoration: none;
    }
    .cw-toc-chip:hover {
      color: var(--accent);
      border-color: var(--accent);
    }
    .cw-reader-body {
      max-width: 920px;
      width: 100%;
      margin: 0 auto;
      padding: 26px 32px 64px;
    }
    .cw-heading {
      color: var(--text-primary);
      line-height: 1.3;
      margin-top: 1.6em;
      margin-bottom: 0.6em;
    }
    .cw-h1 {
      font-size: 24px;
      margin-top: 0.2em;
      padding-bottom: 10px;
      border-bottom: 1px solid var(--border);
    }
    .cw-h2 {
      font-size: 19px;
      padding-bottom: 6px;
      border-bottom: 1px solid var(--border);
    }
    .cw-h3 { font-size: 16px; }
    .cw-reader-body p { margin: 0.75em 0; color: var(--text-primary); }
    .cw-list { margin: 0.6em 0; padding-left: 22px; }
    .cw-list li { margin: 0.32em 0; }
    .cw-hr { border: 0; border-top: 1px solid var(--border); margin: 20px 0; }
    .cw-blockquote {
      margin: 14px 0;
      padding: 10px 14px;
      border-left: 3px solid var(--border-strong);
      background: var(--bg-elevated);
      border-radius: 0 8px 8px 0;
      color: var(--text-secondary);
    }
    .cw-baseline-callout {
      border-left-color: var(--accent);
      background: var(--accent-soft);
      color: var(--text-primary);
    }
    .cw-inline-code {
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      border-radius: 4px;
      padding: 1px 5px;
      font-size: 12.5px;
    }
    .cw-code-card {
      margin: 14px 0;
      border: 1px solid var(--border);
      border-radius: 8px;
      overflow: hidden;
      background: var(--bg-code);
    }
    .cw-code-header {
      padding: 5px 12px;
      font-size: 11px;
      font-weight: 600;
      text-transform: uppercase;
      color: var(--text-muted);
      background: var(--bg-elevated);
      border-bottom: 1px solid var(--border);
    }
    .cw-code-block {
      margin: 0;
      padding: 12px 14px;
      overflow-x: auto;
      font-size: 12.5px;
      line-height: 1.55;
    }
    .cw-table-wrap {
      overflow-x: auto;
      margin: 14px 0;
      border: 1px solid var(--border);
      border-radius: 8px;
    }
    .cw-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    .cw-table th, .cw-table td {
      padding: 9px 12px;
      border-bottom: 1px solid var(--border);
    }
    .cw-table th {
      background: var(--bg-elevated);
      font-weight: 600;
      color: var(--text-secondary);
    }
    .cw-table tr:last-child td { border-bottom: none; }
    /* Interactive Links & Badges */
    .cw-source-link, .cw-wiki-link, .cw-ext-link, .cw-anchor-link, .cw-rel-link {
      color: var(--accent);
      text-decoration: none;
      font-weight: 500;
    }
    .cw-source-link:hover, .cw-wiki-link:hover, .cw-ext-link:hover {
      text-decoration: underline;
    }
    .cw-line-badge {
      display: inline-block;
      margin-left: 5px;
      padding: 0 6px;
      border-radius: 5px;
      font-family: "JetBrains Mono", Consolas, monospace;
      font-size: 11px;
      font-weight: 600;
      background: var(--accent-soft);
      color: var(--accent);
      border: 1px solid var(--accent);
      vertical-align: baseline;
    }
    .cw-blocked-link {
      color: var(--text-muted);
      text-decoration: line-through;
      cursor: not-allowed;
    }
    /* Mermaid Diagram Card */
    .cw-mermaid-card {
      margin: 18px 0;
      border: 1px solid var(--border);
      border-radius: 10px;
      background: var(--bg-panel);
      overflow: hidden;
      box-shadow: var(--shadow);
    }
    .cw-mermaid-toolbar {
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 8px 12px;
      background: var(--bg-elevated);
      border-bottom: 1px solid var(--border);
    }
    .cw-mermaid-label {
      font-size: 11.5px;
      font-weight: 700;
      color: var(--text-secondary);
      text-transform: uppercase;
      letter-spacing: 0.04em;
    }
    .cw-mermaid-actions {
      display: flex;
      gap: 5px;
    }
    .cw-btn-sm {
      background: var(--bg-panel);
      color: var(--text-primary);
      border: 1px solid var(--border);
      border-radius: 5px;
      padding: 3px 8px;
      font-size: 11.5px;
      font-weight: 600;
      cursor: pointer;
    }
    .cw-btn-sm:hover {
      border-color: var(--accent);
      color: var(--accent);
    }
    .cw-mermaid-stage {
      padding: 16px;
      overflow: auto;
      min-height: 80px;
    }
    .cw-mermaid-canvas {
      transform-origin: top left;
      transition: transform 0.14s ease;
    }
    .cw-offline-note {
      font-size: 11.5px;
      font-weight: 600;
      color: var(--warn-fg);
      background: var(--warn-bg);
      padding: 5px 10px;
      border-radius: 6px;
      margin-bottom: 8px;
    }
    .cw-mermaid-source, .cw-mermaid-raw {
      margin: 0;
      padding: 12px;
      background: var(--bg-code);
      border-radius: 6px;
      overflow-x: auto;
      font-size: 12px;
    }
    /* Right Inspector */
    .cw-inspector {
      background: var(--bg-panel);
      border-left: 1px solid var(--border);
      height: 100vh;
      overflow-y: auto;
      padding: 14px;
      display: flex;
      flex-direction: column;
      gap: 14px;
    }
    .cw-card {
      background: var(--bg-elevated);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 12px;
    }
    .cw-card.focused {
      border-color: var(--accent);
      box-shadow: 0 0 0 2px var(--accent-soft);
    }
    .cw-card-title {
      margin: 0 0 8px;
      font-size: 12px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.04em;
      color: var(--text-secondary);
      display: flex;
      align-items: center;
      justify-content: space-between;
    }
    .cw-ref-btn {
      display: block;
      width: 100%;
      text-align: left;
      background: var(--bg-panel);
      color: var(--text-primary);
      border: 1px solid var(--border);
      border-radius: 7px;
      padding: 7px 9px;
      margin-bottom: 6px;
      cursor: pointer;
      font-size: 12px;
    }
    .cw-ref-btn:hover { border-color: var(--accent); }
    .cw-snippet-table {
      width: 100%;
      border-collapse: collapse;
      font-family: "JetBrains Mono", Consolas, monospace;
      font-size: 11.5px;
      background: var(--bg-code);
      border-radius: 6px;
      overflow: hidden;
    }
    .cw-snippet-row.hl {
      background: var(--bg-highlight);
    }
    .cw-snippet-ln {
      user-select: none;
      text-align: right;
      padding: 2px 8px;
      color: var(--text-muted);
      border-right: 1px solid var(--border);
      width: 42px;
    }
    .cw-snippet-code {
      padding: 2px 8px;
      white-space: pre;
    }
    .cw-snippet-wrap {
      overflow-x: auto;
      border: 1px solid var(--border);
      border-radius: 7px;
      margin-top: 8px;
    }
    .cw-trace-card {
      border: 1px solid var(--border);
      border-radius: 10px;
      background: var(--bg-panel);
      padding: 16px;
      margin-bottom: 16px;
    }
    .cw-loc-step {
      display: flex;
      align-items: flex-start;
      justify-content: space-between;
      gap: 10px;
      padding: 10px 12px;
      border: 1px solid var(--border);
      border-radius: 8px;
      background: var(--bg-elevated);
      margin-top: 8px;
      cursor: pointer;
    }
    .cw-loc-step:hover { border-color: var(--accent); }
    .cw-empty {
      color: var(--text-muted);
      font-size: 12.5px;
      padding: 8px 2px;
    }
  </style>
</head>
<body>
  <div class="cw-shell">
    <aside class="cw-sidebar" aria-label="Wiki Navigation">
      <div class="cw-brand">
        <div class="cw-brand-top">
          <h1 class="cw-brand-title" id="cw-brand-title">__PORTAL_TITLE_ESCAPED__</h1>
          <button type="button" class="cw-theme-btn" id="cw-theme-toggle" title="Toggle Dark/Light Theme">Theme</button>
        </div>
        <div class="cw-meta-row" id="cw-brand-meta"></div>
      </div>
      <div class="cw-search-box">
        <input type="search" id="cw-search" class="cw-search-input" placeholder="Search docs, symbols, or source files (/)" autocomplete="off">
      </div>
      <nav class="cw-tabs" role="tablist">
        <button type="button" class="cw-tab-btn active" data-tab="docs" role="tab">Living Docs</button>
        <button type="button" class="cw-tab-btn" data-tab="codemaps" role="tab">Codemap Traces</button>
        <button type="button" class="cw-tab-btn" data-tab="sources" role="tab">Reverse Source Index</button>
      </nav>
      <div class="cw-nav-list" id="cw-nav-list"></div>
    </aside>

    <main class="cw-reader" id="cw-reader">
      <header class="cw-reader-header">
        <div class="cw-reader-path" id="cw-reader-path"></div>
        <div class="cw-toc-bar" id="cw-toc-bar"></div>
      </header>
      <article class="cw-reader-body" id="cw-reader-body"></article>
    </main>

    <aside class="cw-inspector" id="cw-inspector" aria-label="Reverse Impact Inspector">
      <section class="cw-card" id="cw-impact-card">
        <h2 class="cw-card-title">Reverse Impact Inspector</h2>
        <div id="cw-impact-body" class="cw-empty">Select any #L source badge or source file to inspect referencing docs.</div>
      </section>
      <section class="cw-card" id="cw-drawer-card">
        <h2 class="cw-card-title">Source Preview Drawer</h2>
        <div id="cw-drawer-body" class="cw-empty"></div>
      </section>
      <section class="cw-card" id="cw-doc-sources-card">
        <h2 class="cw-card-title">Anchored Sources in Active Doc</h2>
        <div id="cw-doc-sources-body" class="cw-empty"></div>
      </section>
    </aside>
  </div>

  <script id="code-wiki-data" type="application/json">__PORTAL_DATA_JSON__</script>
  __MERMAID_SCRIPT_TAG__
  <script>
  (function () {
    "use strict";
    var rawEl = document.getElementById("code-wiki-data");
    var DATA = JSON.parse(rawEl ? rawEl.textContent : "{}");

    var state = {
      tab: "docs",
      query: "",
      activeKind: "doc",
      activePath: (DATA.pages && DATA.pages[0]) ? DATA.pages[0].path : ((DATA.codemaps && DATA.codemaps[0]) ? DATA.codemaps[0].path : ""),
      selectedSource: null,
      selectedStart: null,
      selectedEnd: null,
      theme: "dark"
    };
    if (!DATA.pages || DATA.pages.length === 0) {
      if (DATA.codemaps && DATA.codemaps.length > 0) {
        state.tab = "codemaps";
        state.activeKind = "codemap";
      }
    }

    function safeGetTheme() {
      try {
        var saved = window.localStorage.getItem("code-wiki-theme");
        if (saved === "light" || saved === "dark") return saved;
      } catch (_e) {}
      if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
        return "light";
      }
      return "dark";
    }

    function applyTheme(theme) {
      state.theme = theme;
      document.documentElement.setAttribute("data-theme", theme);
      var btn = document.getElementById("cw-theme-toggle");
      if (btn) btn.textContent = theme === "dark" ? "Light" : "Dark";
      try { window.localStorage.setItem("code-wiki-theme", theme); } catch (_e) {}
    }

    function el(tag, cls, text) {
      var node = document.createElement(tag);
      if (cls) node.className = cls;
      if (text !== undefined && text !== null) node.textContent = String(text);
      return node;
    }

    function clearNode(node) {
      while (node.firstChild) node.removeChild(node.firstChild);
    }

    function formatAnchor(s, e) {
      if (!s) return "";
      if (!e || e === s) return "#L" + s;
      return "#L" + s + "-L" + e;
    }

    function buildExternalSourceUrl(srcPath, s, e) {
      if (!DATA.repo_url) return null;
      var ref = DATA.commit_full || DATA.commit_sha || "HEAD";
      var encodedPath = srcPath.split("/").map(encodeURIComponent).join("/");
      var url = DATA.repo_url + "/blob/" + encodeURIComponent(ref) + "/" + encodedPath;
      if (s) {
        url += "#L" + s + (e && e !== s ? "-L" + e : "");
      }
      return url;
    }

    function renderBrandMeta() {
      var meta = document.getElementById("cw-brand-meta");
      clearNode(meta);
      if (DATA.commit_sha) {
        meta.appendChild(el("span", "cw-pill cw-mono", "HEAD " + DATA.commit_sha));
      }
      meta.appendChild(el("span", "cw-pill", (DATA.pages ? DATA.pages.length : 0) + " docs"));
      meta.appendChild(el("span", "cw-pill", Object.keys(DATA.by_source || {}).length + " sources"));
      if (DATA.repo_url) {
        var repoLink = el("a", "cw-ext-link", "Repository");
        repoLink.href = DATA.repo_url;
        repoLink.target = "_blank";
        repoLink.rel = "noopener noreferrer";
        meta.appendChild(repoLink);
      }
    }

    function matchesQuery(haystack) {
      if (!state.query) return true;
      return String(haystack || "").toLowerCase().indexOf(state.query) !== -1;
    }

    function renderNavList() {
      var list = document.getElementById("cw-nav-list");
      clearNode(list);
      var count = 0;

      if (state.tab === "docs") {
        (DATA.pages || []).forEach(function (page) {
          var searchBlob = [page.title, page.path, (page.headings_text || ""), (page.symbols_text || "")].join(" ");
          if (!matchesQuery(searchBlob)) return;
          count++;
          var btn = el("button", "cw-nav-item" + (state.activeKind === page.kind && state.activePath === page.path ? " active" : ""));
          btn.type = "button";
          var top = el("div", "cw-nav-item-title");
          top.appendChild(el("span", "", page.title));
          top.appendChild(el("span", "cw-pill" + (page.is_core ? " cw-pill-core" : ""), page.badge));
          btn.appendChild(top);
          btn.appendChild(el("div", "cw-nav-item-sub cw-mono", page.path));
          btn.addEventListener("click", function () {
            openWikiTarget(page.path, "");
          });
          list.appendChild(btn);
        });
      } else if (state.tab === "codemaps") {
        (DATA.codemaps || []).forEach(function (cm) {
          var searchBlob = [cm.title, cm.path, cm.search_blob || ""].join(" ");
          if (!matchesQuery(searchBlob)) return;
          count++;
          var btn = el("button", "cw-nav-item" + (state.activeKind === "codemap" && state.activePath === cm.path ? " active" : ""));
          btn.type = "button";
          var top = el("div", "cw-nav-item-title");
          top.appendChild(el("span", "", cm.title));
          top.appendChild(el("span", "cw-pill", cm.traces.length + " trace(s)"));
          btn.appendChild(top);
          btn.appendChild(el("div", "cw-nav-item-sub cw-mono", cm.path));
          btn.addEventListener("click", function () {
            state.activeKind = "codemap";
            state.activePath = cm.path;
            renderNavList();
            renderCodemapReader(cm);
            renderActiveDocSources(DATA.by_doc[cm.path] || []);
          });
          list.appendChild(btn);
        });
      } else if (state.tab === "sources") {
        var sources = Object.keys(DATA.by_source || {}).sort();
        sources.forEach(function (srcPath) {
          var refs = DATA.by_source[srcPath] || [];
          var syms = [];
          refs.forEach(function (r) {
            (r.symbols || []).forEach(function (s) { if (syms.indexOf(s) === -1) syms.push(s); });
          });
          var searchBlob = srcPath + " " + syms.join(" ") + " " + refs.map(function (r) { return r.doc_path + " " + r.section; }).join(" ");
          if (!matchesQuery(searchBlob)) return;
          count++;
          var btn = el("button", "cw-nav-item" + (state.selectedSource === srcPath ? " active" : ""));
          btn.type = "button";
          var top = el("div", "cw-nav-item-title");
          var shortName = srcPath.split("/").pop();
          top.appendChild(el("span", "cw-mono", shortName));
          top.appendChild(el("span", "cw-pill", refs.length + " ref(s)"));
          btn.appendChild(top);
          btn.appendChild(el("div", "cw-nav-item-sub cw-mono", srcPath));
          btn.addEventListener("click", function () {
            var first = refs[0] || {};
            inspectSource(srcPath, first.start_line || null, first.end_line || null, true);
            renderNavList();
          });
          list.appendChild(btn);
        });
      }

      if (count === 0) {
        list.appendChild(el("div", "cw-empty", "No matching items found."));
      }
    }

    function openWikiTarget(targetPath, anchorSlug) {
      var page = (DATA.pages || []).find(function (p) { return p.path === targetPath; });
      if (page) {
        state.activeKind = page.kind;
        state.activePath = page.path;
        if (state.tab === "codemaps") {
          setActiveTab("docs");
        } else {
          renderNavList();
        }
        renderPageReader(page, anchorSlug);
        renderActiveDocSources(DATA.by_doc[page.path] || []);
        return;
      }
      var cm = (DATA.codemaps || []).find(function (c) { return c.path === targetPath; });
      if (cm) {
        state.activeKind = "codemap";
        state.activePath = cm.path;
        setActiveTab("codemaps");
        renderCodemapReader(cm);
        renderActiveDocSources(DATA.by_doc[cm.path] || []);
      }
    }

    function setActiveTab(tabName) {
      state.tab = tabName;
      document.querySelectorAll(".cw-tab-btn").forEach(function (b) {
        b.classList.toggle("active", b.getAttribute("data-tab") === tabName);
      });
      renderNavList();
    }

    function renderPageReader(page, anchorSlug) {
      var pathBar = document.getElementById("cw-reader-path");
      var tocBar = document.getElementById("cw-toc-bar");
      var body = document.getElementById("cw-reader-body");
      clearNode(pathBar);
      clearNode(tocBar);

      pathBar.appendChild(el("span", "cw-pill" + (page.is_core ? " cw-pill-core" : ""), page.badge));
      pathBar.appendChild(el("span", "cw-mono", page.path));
      if (page.baseline_sha) {
        var baseTxt = "Baseline " + page.baseline_sha + (page.baseline_date ? " (" + page.baseline_date + ")" : "");
        pathBar.appendChild(el("span", "cw-pill cw-mono", baseTxt));
      }

      (page.headings || []).forEach(function (h) {
        if (h.level <= 3) {
          var chip = el("a", "cw-toc-chip", h.text);
          chip.href = "#" + h.slug;
          tocBar.appendChild(chip);
        }
      });

      // page.html is pre-sanitized on the Python export side via html.escape + strict URL allowlisting
      body.innerHTML = page.html;
      wireReaderInteractions(body);
      renderMermaidCards(body);

      if (anchorSlug) {
        var targetEl = document.getElementById(anchorSlug);
        if (targetEl) {
          targetEl.scrollIntoView({ behavior: "smooth", block: "start" });
          return;
        }
      }
      document.getElementById("cw-reader").scrollTop = 0;
    }

    function renderCodemapReader(cm) {
      var pathBar = document.getElementById("cw-reader-path");
      var tocBar = document.getElementById("cw-toc-bar");
      var body = document.getElementById("cw-reader-body");
      clearNode(pathBar);
      clearNode(tocBar);
      clearNode(body);

      pathBar.appendChild(el("span", "cw-pill", "CODEMAP"));
      pathBar.appendChild(el("span", "cw-mono", cm.path));

      body.appendChild(el("h1", "cw-heading cw-h1", cm.title));
      if (cm.description) {
        body.appendChild(el("p", "", cm.description));
      }

      (cm.traces || []).forEach(function (tr) {
        var card = el("div", "cw-trace-card");
        var heading = "Trace " + tr.id + (tr.title ? ": " + tr.title : "");
        card.appendChild(el("h2", "cw-heading cw-h3", heading));
        if (tr.description) {
          card.appendChild(el("p", "", tr.description));
        }
        (tr.locations || []).forEach(function (loc) {
          var step = el("div", "cw-loc-step");
          var left = el("div", "");
          var titleLine = el("div", "cw-mono", (loc.id ? "[" + loc.id + "] " : "") + loc.path + (loc.lineNumber ? "#L" + loc.lineNumber : ""));
          left.appendChild(titleLine);
          if (loc.description) {
            left.appendChild(el("div", "cw-nav-item-sub", loc.description));
          }
          step.appendChild(left);
          if (loc.symbol) {
            step.appendChild(el("span", "cw-pill cw-pill-sym cw-mono", loc.symbol));
          }
          step.addEventListener("click", function () {
            inspectSource(loc.path, loc.lineNumber || null, loc.lineNumber || null, true);
          });
          card.appendChild(step);
        });
        body.appendChild(card);
      });
    }

    function wireReaderInteractions(container) {
      container.querySelectorAll(".cw-wiki-link").forEach(function (a) {
        a.addEventListener("click", function (ev) {
          ev.preventDefault();
          openWikiTarget(a.getAttribute("data-wiki-target") || "", a.getAttribute("data-wiki-anchor") || "");
        });
      });

      container.querySelectorAll(".cw-source-link").forEach(function (a) {
        a.addEventListener("click", function (ev) {
          ev.preventDefault();
          var src = a.getAttribute("data-source-path") || "";
          var s = parseInt(a.getAttribute("data-start-line") || "", 10) || null;
          var e = parseInt(a.getAttribute("data-end-line") || "", 10) || s;
          inspectSource(src, s, e, true);
        });
      });

      container.querySelectorAll(".cw-mermaid-card").forEach(function (card) {
        var zoom = 1;
        var showingSource = false;
        var mId = card.getAttribute("data-mermaid-id");
        var canvas = document.getElementById("canvas-" + mId);
        var rawPre = document.getElementById("raw-" + mId);
        var stage = card.querySelector(".cw-mermaid-stage");

        card.querySelectorAll("[data-mmd-action]").forEach(function (btn) {
          btn.addEventListener("click", function () {
            var act = btn.getAttribute("data-mmd-action");
            if (act === "zoom-in") {
              zoom = Math.min(2.5, Math.round((zoom + 0.2) * 10) / 10);
            } else if (act === "zoom-out") {
              zoom = Math.max(0.4, Math.round((zoom - 0.2) * 10) / 10);
            } else if (act === "zoom-reset") {
              zoom = 1;
            } else if (act === "toggle-source") {
              showingSource = !showingSource;
              if (rawPre && stage) {
                rawPre.hidden = !showingSource;
                stage.hidden = showingSource;
              }
              btn.textContent = showingSource ? "View Diagram" : "View Source";
              return;
            }
            if (canvas) {
              canvas.style.transform = "scale(" + zoom + ")";
            }
            var resetBtn = card.querySelector('[data-mmd-action="zoom-reset"]');
            if (resetBtn) resetBtn.textContent = Math.round(zoom * 100) + "%";
          });
        });
      });
    }

    function showMermaidFallback(card) {
      var mId = card.getAttribute("data-mermaid-id");
      var canvas = document.getElementById("canvas-" + mId);
      var fb = document.getElementById("fallback-" + mId);
      if (canvas) canvas.hidden = true;
      if (fb) fb.hidden = false;
    }

    function renderMermaidCards(container) {
      var cards = container.querySelectorAll(".cw-mermaid-card");
      if (!cards.length) return;
      var mmd = window.mermaid;
      if (!mmd || typeof mmd.render !== "function") {
        cards.forEach(showMermaidFallback);
        return;
      }
      try {
        mmd.initialize({
          startOnLoad: false,
          securityLevel: "strict",
          theme: state.theme === "dark" ? "dark" : "default"
        });
      } catch (_e) {}

      cards.forEach(function (card, idx) {
        var mId = card.getAttribute("data-mermaid-id");
        var code = (DATA.mermaid_blocks || {})[mId] || "";
        var canvas = document.getElementById("canvas-" + mId);
        var fb = document.getElementById("fallback-" + mId);
        if (!code || !canvas) {
          showMermaidFallback(card);
          return;
        }
        try {
          var renderId = "cw-svg-" + mId.replace(/[^A-Za-z0-9_-]/g, "_") + "-" + idx + "-" + Date.now();
          var out = mmd.render(renderId, code);
          if (out && typeof out.then === "function") {
            out.then(function (res) {
              canvas.innerHTML = res.svg || res;
              canvas.hidden = false;
              if (fb) fb.hidden = true;
            }).catch(function () {
              showMermaidFallback(card);
            });
          } else if (typeof out === "string") {
            canvas.innerHTML = out;
            canvas.hidden = false;
            if (fb) fb.hidden = true;
          } else {
            showMermaidFallback(card);
          }
        } catch (_err) {
          showMermaidFallback(card);
        }
      });
    }

    function inspectSource(srcPath, startLine, endLine, pulseFocus) {
      state.selectedSource = srcPath;
      state.selectedStart = startLine;
      state.selectedEnd = endLine || startLine;

      var impactCard = document.getElementById("cw-impact-card");
      var impactBody = document.getElementById("cw-impact-body");
      clearNode(impactBody);

      if (!srcPath) {
        impactBody.textContent = "Select any #L source badge or source file to inspect referencing docs.";
        return;
      }

      var headerBox = el("div", "");
      headerBox.appendChild(el("div", "cw-mono", srcPath + formatAnchor(startLine, endLine)));
      var extUrl = buildExternalSourceUrl(srcPath, startLine, endLine);
      if (extUrl) {
        var extLink = el("a", "cw-ext-link", "Open in Repository " + formatAnchor(startLine, endLine));
        extLink.href = extUrl;
        extLink.target = "_blank";
        extLink.rel = "noopener noreferrer";
        headerBox.appendChild(extLink);
      }
      impactBody.appendChild(headerBox);

      var refs = (DATA.by_source && DATA.by_source[srcPath]) ? DATA.by_source[srcPath] : [];
      var symSet = [];
      refs.forEach(function (r) {
        (r.symbols || []).forEach(function (s) { if (symSet.indexOf(s) === -1) symSet.push(s); });
      });
      if (symSet.length) {
        var symRow = el("div", "cw-meta-row");
        symSet.forEach(function (s) {
          symRow.appendChild(el("span", "cw-pill cw-pill-sym cw-mono", s));
        });
        impactBody.appendChild(symRow);
      }

      var subHdr = el("div", "cw-meta-row", "Referenced by " + refs.length + " living doc / codemap anchor(s):");
      subHdr.style.marginBottom = "6px";
      impactBody.appendChild(subHdr);

      refs.forEach(function (r) {
        var btn = el("button", "cw-ref-btn");
        btn.type = "button";
        var lineDesc = r.doc_path + ":" + r.doc_line + (r.start_line ? " (" + formatAnchor(r.start_line, r.end_line) + ")" : "");
        btn.appendChild(el("div", "cw-mono", lineDesc));
        if (r.section) {
          btn.appendChild(el("div", "cw-nav-item-sub", r.section));
        }
        btn.addEventListener("click", function () {
          openWikiTarget(r.doc_path, "");
        });
        impactBody.appendChild(btn);
      });

      renderSourceDrawer(srcPath, startLine, endLine);

      if (pulseFocus && impactCard) {
        impactCard.classList.add("focused");
        impactCard.scrollIntoView({ behavior: "smooth", block: "nearest" });
        window.setTimeout(function () { impactCard.classList.remove("focused"); }, 1200);
      }
    }

    function renderSourceDrawer(srcPath, startLine, endLine) {
      var drawerBody = document.getElementById("cw-drawer-body");
      clearNode(drawerBody);

      if (!DATA.embed_source) {
        drawerBody.appendChild(
          el("div", "cw-empty", "Metadata-only export (--embed-source disabled for source confidentiality).")
        );
        return;
      }
      if (!srcPath || !startLine) {
        drawerBody.appendChild(el("div", "cw-empty", "Click a #L line badge to preview embedded source context."));
        return;
      }

      var eLn = endLine || startLine;
      var key = srcPath + "#L" + startLine + "-L" + eLn;
      var snippet = (DATA.snippets || {})[key];
      if (!snippet) {
        var keys = Object.keys(DATA.snippets || {});
        for (var i = 0; i < keys.length; i++) {
          var cand = DATA.snippets[keys[i]];
          if (cand.source_path === srcPath && cand.context_start <= startLine && startLine <= cand.context_end) {
            snippet = cand;
            break;
          }
        }
      }
      if (!snippet) {
        drawerBody.appendChild(el("div", "cw-empty", "No embedded snippet recorded for " + key + "."));
        return;
      }

      drawerBody.appendChild(el("div", "cw-mono", snippet.source_path + " (L" + snippet.context_start + "-L" + snippet.context_end + ")"));
      var wrap = el("div", "cw-snippet-wrap");
      var tbl = el("table", "cw-snippet-table");
      var tbody = el("tbody");
      (snippet.lines || []).forEach(function (ln) {
        var tr = el("tr", "cw-snippet-row" + (ln.highlighted ? " hl" : ""));
        tr.appendChild(el("td", "cw-snippet-ln", ln.no));
        tr.appendChild(el("td", "cw-snippet-code", ln.text));
        tbody.appendChild(tr);
      });
      tbl.appendChild(tbody);
      wrap.appendChild(tbl);
      drawerBody.appendChild(wrap);
    }

    function renderActiveDocSources(refs) {
      var box = document.getElementById("cw-doc-sources-body");
      clearNode(box);
      if (!refs || !refs.length) {
        box.appendChild(el("div", "cw-empty", "No repository source anchors in this file."));
        return;
      }
      refs.forEach(function (r) {
        var btn = el("button", "cw-ref-btn");
        btn.type = "button";
        var label = r.source_path + formatAnchor(r.start_line, r.end_line);
        btn.appendChild(el("div", "cw-mono", label));
        if (r.symbols && r.symbols.length) {
          btn.appendChild(el("div", "cw-nav-item-sub cw-mono", r.symbols.join(", ")));
        }
        btn.addEventListener("click", function () {
          inspectSource(r.source_path, r.start_line || null, r.end_line || null, true);
        });
        box.appendChild(btn);
      });
    }

    // Wire global controls
    applyTheme(safeGetTheme());
    document.getElementById("cw-theme-toggle").addEventListener("click", function () {
      applyTheme(state.theme === "dark" ? "light" : "dark");
      renderMermaidCards(document.getElementById("cw-reader-body"));
    });

    document.querySelectorAll(".cw-tab-btn").forEach(function (btn) {
      btn.addEventListener("click", function () {
        setActiveTab(btn.getAttribute("data-tab") || "docs");
      });
    });

    var searchInput = document.getElementById("cw-search");
    searchInput.addEventListener("input", function () {
      state.query = searchInput.value.trim().toLowerCase();
      renderNavList();
    });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "/" && document.activeElement !== searchInput) {
        ev.preventDefault();
        searchInput.focus();
      }
    });

    var cdnScript = document.getElementById("cw-mermaid-loader");
    if (cdnScript) {
      cdnScript.addEventListener("load", function () {
        renderMermaidCards(document.getElementById("cw-reader-body"));
      });
      cdnScript.addEventListener("error", function () {
        document.querySelectorAll(".cw-mermaid-card").forEach(showMermaidFallback);
      });
    }

    // Initial render
    renderBrandMeta();
    renderSourceDrawer(null, null, null);
    renderNavList();
    if (state.activePath) {
      openWikiTarget(state.activePath, "");
    }
    var firstSources = Object.keys(DATA.by_source || {}).sort();
    if (firstSources.length > 0) {
      var firstRef = (DATA.by_source[firstSources[0]] || [])[0] || {};
      inspectSource(firstSources[0], firstRef.start_line || null, firstRef.end_line || null, false);
    }
  })();
  </script>
</body>
</html>
"""


_TEMPLATE_PLACEHOLDER_RE = re.compile(
    r"__PORTAL_TITLE_ESCAPED__|__PORTAL_DATA_JSON__|__MERMAID_SCRIPT_TAG__"
)


def export_html_portal(
    repo_root: Path,
    output_path: Path,
    *,
    config_path: Path | None = None,
    title: str | None = None,
    embed_source: bool = False,
    repo_url: str | None = None,
    mermaid_js: str | None = None,
    no_cdn: bool = False,
) -> Path:
    """Export a single self-contained, zero-XSS interactive HTML Code Wiki portal."""
    root = repo_root.resolve()
    wiki_config = _load_validated_wiki_config(root, config_path)

    out_file = (
        output_path.resolve()
        if output_path.is_absolute()
        else (root / output_path).resolve()
    )
    managed_resolved = frozenset(p.resolve() for p in wiki_config.targets)
    xref = build_wiki_xref(root, config_path=config_path)

    normalized_url = (
        normalize_repo_web_url(repo_url)
        if repo_url is not None
        else _detect_git_origin_web_url(root)
    )
    commit_short = _detect_git_head_sha(root, short=True)
    commit_full = _detect_git_head_sha(root, short=False)

    mermaid_blocks: dict[str, str] = {}
    sym_cache: dict[Path, SymbolIndex] = {}
    pages: list[dict[str, object]] = []
    codemaps: list[dict[str, object]] = []
    first_doc_baseline: str | None = None

    for raw_target in wiki_config.targets:
        target = raw_target if raw_target.is_absolute() else (root / raw_target)
        if not target.is_file():
            continue
        rel = _display_path(root, target)
        suffix = target.suffix.lower()

        if suffix == ".md":
            rendered_html, headings, base_sha, base_date = _render_markdown_document(
                root,
                target,
                managed_resolved=managed_resolved,
                sym_cache=sym_cache,
                mermaid_blocks=mermaid_blocks,
            )
            if base_sha and first_doc_baseline is None:
                first_doc_baseline = base_sha
            is_core = _is_core_wiki_page(root, target, wiki_config)
            page_title = (
                str(headings[0]["text"])
                if headings
                else target.stem
            )
            doc_refs = xref.by_doc.get(rel, [])
            doc_syms = sorted({s for r in doc_refs for s in r.symbols})
            pages.append(
                {
                    "kind": "doc",
                    "path": rel,
                    "title": page_title,
                    "is_core": is_core,
                    "badge": "CORE" if is_core else "DOC",
                    "baseline_sha": base_sha,
                    "baseline_date": base_date,
                    "headings": headings,
                    "headings_text": " ".join(str(h["text"]) for h in headings),
                    "symbols_text": " ".join(doc_syms),
                    "html": rendered_html,
                }
            )

        elif suffix == ".mmd":
            mmd_code = target.read_text(encoding="utf-8", errors="replace")
            slug_prefix = re.sub(r"[^A-Za-z0-9]+", "-", rel).strip("-").lower() or "mmd"
            m_id = f"{slug_prefix}-standalone"
            mermaid_blocks[m_id] = mmd_code
            card_html = (
                f'<h1 class="cw-heading cw-h1">{html.escape(target.name, quote=True)}</h1>\n'
                + _render_mermaid_card_html(m_id, mmd_code)
            )
            pages.append(
                {
                    "kind": "diagram",
                    "path": rel,
                    "title": target.name,
                    "is_core": False,
                    "badge": "MMD",
                    "baseline_sha": None,
                    "baseline_date": None,
                    "headings": [],
                    "headings_text": target.name,
                    "symbols_text": "",
                    "html": card_html,
                }
            )

        elif suffix == ".json":
            raw_json = target.read_text(encoding="utf-8", errors="replace")
            try:
                cm_data = json.loads(raw_json)
            except json.JSONDecodeError:
                continue
            if not isinstance(cm_data, dict):
                continue
            cm_title = str(cm_data.get("title") or target.stem)
            cm_desc = (
                str(cm_data["description"])
                if isinstance(cm_data.get("description"), str)
                else ""
            )
            clean_traces: list[dict[str, object]] = []
            search_tokens: list[str] = [cm_title, rel]
            for tr_idx, tr in enumerate(cm_data.get("traces") or []):
                if not isinstance(tr, dict):
                    continue
                tr_id = tr.get("id", tr_idx + 1)
                tr_title = str(tr.get("title") or tr.get("name") or "")
                tr_desc = (
                    str(tr["description"])
                    if isinstance(tr.get("description"), str)
                    else ""
                )
                search_tokens.extend([tr_title, tr_desc])
                clean_locs: list[dict[str, object]] = []
                for loc in tr.get("locations") or []:
                    if not isinstance(loc, dict):
                        continue
                    l_path = str(loc.get("path") or "").strip()
                    l_no = loc.get("lineNumber")
                    l_sym = (
                        loc["symbol"].strip()
                        if isinstance(loc.get("symbol"), str)
                        else ""
                    )
                    l_desc = (
                        str(loc["description"])
                        if isinstance(loc.get("description"), str)
                        else ""
                    )
                    search_tokens.extend([l_path, l_sym, l_desc])
                    clean_locs.append(
                        {
                            "id": str(loc.get("id") or ""),
                            "path": l_path,
                            "lineNumber": l_no
                            if (isinstance(l_no, int) and not isinstance(l_no, bool))
                            else None,
                            "symbol": l_sym,
                            "description": l_desc,
                        }
                    )
                clean_traces.append(
                    {
                        "id": tr_id,
                        "title": tr_title,
                        "description": tr_desc,
                        "locations": clean_locs,
                    }
                )
            codemaps.append(
                {
                    "path": rel,
                    "title": cm_title,
                    "description": cm_desc,
                    "traces": clean_traces,
                    "search_blob": " ".join(tok for tok in search_tokens if tok),
                }
            )

    def _serialize_refs(
        ref_map: dict[str, list[DocReference]],
    ) -> dict[str, list[dict[str, object]]]:
        return {
            key: [
                {
                    "doc_path": r.doc_path,
                    "section": r.section,
                    "doc_line": r.doc_line,
                    "source_path": r.source_path,
                    "start_line": r.start_line,
                    "end_line": r.end_line,
                    "symbols": list(r.symbols),
                }
                for r in refs
            ]
            for key, refs in ref_map.items()
        }

    resolved_title = (title.strip() if title and title.strip() else root.name) or "Code Wiki"
    snippets = (
        _collect_embedded_snippets(root, xref, context_lines=3)
        if embed_source
        else {}
    )

    portal_payload: dict[str, object] = {
        "title": resolved_title,
        "commit_sha": commit_short or first_doc_baseline or "",
        "commit_full": commit_full or commit_short or first_doc_baseline or "",
        "repo_url": normalized_url,
        "embed_source": bool(embed_source),
        "pages": pages,
        "codemaps": codemaps,
        "mermaid_blocks": mermaid_blocks,
        "by_source": _serialize_refs(xref.by_source),
        "by_doc": _serialize_refs(xref.by_doc),
        "intra_wiki_links": xref.intra_wiki_links,
        "snippets": snippets,
    }

    safe_json = _serialize_json_for_script_tag(portal_payload)
    mermaid_script = _build_mermaid_script_block(mermaid_js, no_cdn=no_cdn)
    escaped_title = html.escape(resolved_title, quote=True)

    replacements = {
        "__PORTAL_TITLE_ESCAPED__": escaped_title,
        "__PORTAL_DATA_JSON__": safe_json,
        "__MERMAID_SCRIPT_TAG__": mermaid_script,
    }
    rendered_portal = _TEMPLATE_PLACEHOLDER_RE.sub(
        lambda m: replacements[m.group(0)],
        _PORTAL_HTML_TEMPLATE,
    )

    out_file.parent.mkdir(parents=True, exist_ok=True)
    out_file.write_text(rendered_portal, encoding="utf-8")
    return out_file


# ---------------------------------------------------------------------------
# CLI Entrypoints
# ---------------------------------------------------------------------------


def _build_impact_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Trace modified source files back to impacted Code Wiki living documents and Codemap traces.",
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
        "--files",
        nargs="+",
        action="extend",
        default=None,
        help="Explicit changed source file path(s) (repo-relative or absolute)",
    )
    parser.add_argument(
        "--git-range",
        type=str,
        default=None,
        help="Git revision range (<base>..<head> or <base>...<head>) to inspect via git diff",
    )
    parser.add_argument(
        "--format",
        choices=("text", "markdown", "json"),
        default="text",
        help="Output report format (default: text)",
    )
    parser.add_argument(
        "--fail-on-impact",
        action="store_true",
        help="Exit with code 1 when at least one managed Code Wiki file is impacted",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional file path to write the report instead of stdout",
    )
    return parser


def run_impact_cli(argv: Sequence[str] | None = None) -> int:
    parser = _build_impact_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()

    _, config_errors = load_wiki_config(root, args.config)
    if config_errors:
        for err in config_errors:
            print(
                f"❌ {err.path}:{err.line} [{err.rule}] {err.message}",
                file=sys.stderr,
            )
        return 1

    if args.files is not None:
        raw_changed = list(args.files)
    elif args.git_range is not None:
        raw_changed = _resolve_git_range_files(root, args.git_range)
    else:
        raw_changed = _resolve_working_tree_or_last_commit_files(root)

    normalized_changed: list[str] = []
    seen: set[str] = set()
    for item in raw_changed:
        norm = _normalize_changed_file(root, item)
        if norm and norm not in seen:
            seen.add(norm)
            normalized_changed.append(norm)

    try:
        impacts = analyze_impact(
            root, changed_files=normalized_changed, config_path=args.config
        )
    except ValueError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1
    report = _format_impact_report(
        normalized_changed, impacts, fmt=args.format
    )

    if args.output is not None:
        out_path = (
            args.output
            if args.output.is_absolute()
            else (Path.cwd() / args.output)
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report, encoding="utf-8")
    else:
        sys.stdout.write(report)

    if args.fail_on_impact and impacts:
        return 1
    return 0


def _build_export_parser(prog: str | None = None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Export a single-file, zero-XSS interactive HTML Code Wiki portal.",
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
        "--output",
        type=Path,
        default=Path("code-wiki.html"),
        help="Destination HTML file path (default: code-wiki.html)",
    )
    parser.add_argument(
        "--title",
        type=str,
        default=None,
        help="Custom Wiki portal title (defaults to repository directory name)",
    )
    parser.add_argument(
        "--embed-source",
        action="store_true",
        help="Opt-in: embed referenced #L source code snippets (±3 context lines) for offline preview",
    )
    parser.add_argument(
        "--repo-url",
        type=str,
        default=None,
        help="HTTPS/SSH repository URL for external source links (credentials automatically stripped)",
    )
    parser.add_argument(
        "--mermaid-js",
        type=str,
        default=None,
        help="Custom Mermaid JS CDN URL or local mermaid.min.js path for inline air-gapped embedding",
    )
    parser.add_argument(
        "--no-cdn",
        action="store_true",
        help="Omit external CDN script tags for strict offline / CSP compliance",
    )
    return parser


def run_export_cli(argv: Sequence[str] | None = None) -> int:
    parser = _build_export_parser()
    args = parser.parse_args(argv)
    root = args.root.resolve()
    out_target = (
        args.output
        if args.output.is_absolute()
        else (Path.cwd() / args.output)
    )

    try:
        written = export_html_portal(
            root,
            out_target,
            config_path=args.config,
            title=args.title,
            embed_source=args.embed_source,
            repo_url=args.repo_url,
            mermaid_js=args.mermaid_js,
            no_cdn=args.no_cdn,
        )
    except (ValueError, FileNotFoundError, OSError) as exc:
        print(f"❌ Code Wiki export failed: {exc}", file=sys.stderr)
        return 1

    print(f"✅ Exported Code Wiki HTML portal to {written}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "impact":
        return run_impact_cli(args_list[1:])
    if args_list and args_list[0] == "export":
        return run_export_cli(args_list[1:])

    parser = argparse.ArgumentParser(
        description="Code Wiki Reverse Impact Analyzer & Interactive HTML Portal Exporter."
    )
    sub = parser.add_subparsers(dest="subcommand", required=True)
    sub.add_parser("impact", help="Analyze reverse source-to-doc impact")
    sub.add_parser("export", help="Export single-file interactive HTML portal")
    parser.parse_args(args_list)
    return 0


if __name__ == "__main__":
    sys.exit(main())
