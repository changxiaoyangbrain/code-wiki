#!/usr/bin/env python3
"""Zero-dependency cold-start repository scanner and Code Wiki bootstrapper.

Discovers source files (respecting `.gitignore` via `git ls-files` when inside a
Git worktree, or falling back to a vendor-excluding directory walk), summarizes
language and module topology, ranks architectural entrypoints, indexes
multi-language `#L` symbol spans via `symbol_indexers`, and bootstraps a
self-verified `.code-wiki.json` + `docs/architecture.md` skeleton.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from symbol_indexers import (  # noqa: E402
    SymbolIndex,
    load_file_symbols,
    supports_symbol_indexing,
)
from verify_code_wiki_links import MACHINE_PATH_RE, verify_paths  # noqa: E402

_ALWAYS_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
    }
)

EXCLUDED_VENDOR_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "dist",
        "build",
        "target",
        ".next",
        ".turbo",
        "vendor",
        "coverage",
    }
)

_EXTENSION_LANGUAGE_MAP: dict[str, str] = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".mts": "TypeScript",
    ".cts": "TypeScript",
    ".tsx": "TSX",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".jsx": "JSX",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".md": "Markdown",
    ".mdx": "Markdown",
    ".mmd": "Mermaid",
    ".json": "JSON",
    ".yml": "YAML",
    ".yaml": "YAML",
    ".sh": "Shell",
    ".bash": "Shell",
    ".zsh": "Shell",
    ".html": "HTML",
    ".htm": "HTML",
    ".css": "CSS",
    ".scss": "CSS",
    ".sql": "SQL",
    ".toml": "TOML",
    ".c": "C",
    ".h": "C",
    ".cc": "C++",
    ".cpp": "C++",
    ".cxx": "C++",
    ".hpp": "C++",
    ".cs": "C#",
    ".rb": "Ruby",
    ".php": "PHP",
    ".kt": "Kotlin",
    ".kts": "Kotlin",
    ".swift": "Swift",
}

_FILENAME_LANGUAGE_MAP: dict[str, str] = {
    "Dockerfile": "Dockerfile",
    "Makefile": "Makefile",
}

_SKIP_ENTRYPOINT_NAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "Cargo.lock",
        "poetry.lock",
        "uv.lock",
        "go.sum",
        "tsconfig.json",
        "package.json",
    }
)

_ROUTE_SEGMENTS: frozenset[str] = frozenset(
    {
        "api",
        "routes",
        "router",
        "routers",
        "controllers",
        "controller",
        "handlers",
        "handler",
        "pages",
        "endpoints",
        "views",
    }
)

_DOMAIN_SEGMENTS: frozenset[str] = frozenset(
    {
        "services",
        "service",
        "models",
        "model",
        "core",
        "domain",
        "engine",
        "pkg",
        "internal",
        "scripts",
    }
)

_TEST_DIR_SEGMENTS: frozenset[str] = frozenset(
    {"tests", "test", "__tests__", "testdata", "fixtures"}
)


def _is_inside_repo(repo_root: Path, target_path: Path) -> bool:
    try:
        target_path.resolve().relative_to(repo_root.resolve())
        return True
    except ValueError:
        return False


def _run_git(repo_root: Path, args: Sequence[str]) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _is_git_ignored(repo_root: Path, rel_entry: str) -> bool:
    for probe in (rel_entry, f"{rel_entry}/"):
        proc = _run_git(repo_root, ["check-ignore", "-q", "--", probe])
        if proc is not None and proc.returncode == 0:
            return True
    return False


def _discover_repo_files(repo_root: Path) -> tuple[list[str], bool, bool, str]:
    """Return `(sorted_rel_paths, in_git_worktree, has_git_commit, commit_sha)`."""
    in_git = False
    has_git_commit = False
    commit_sha = "0000000"

    wt_proc = _run_git(repo_root, ["rev-parse", "--is-inside-work-tree"])
    if wt_proc is not None and wt_proc.returncode == 0 and wt_proc.stdout.strip() == "true":
        head_proc = _run_git(repo_root, ["rev-parse", "--short", "HEAD"])
        if head_proc is not None and head_proc.returncode == 0 and head_proc.stdout.strip():
            has_git_commit = True
            commit_sha = head_proc.stdout.strip()

        ls_proc = _run_git(
            repo_root,
            ["ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        )
        if ls_proc is not None and ls_proc.returncode == 0:
            in_git = True
            seen: set[str] = set()
            discovered: list[str] = []
            for raw_entry in ls_proc.stdout.split("\0"):
                if not raw_entry:
                    continue
                rel_posix = Path(raw_entry).as_posix()
                if rel_posix in seen:
                    continue
                parts = Path(rel_posix).parts
                if any(part in _ALWAYS_SKIP_DIRS for part in parts):
                    continue
                candidate = repo_root / raw_entry
                if not candidate.is_file() or not _is_inside_repo(repo_root, candidate):
                    continue
                seen.add(rel_posix)
                discovered.append(rel_posix)
            discovered.sort()
            return discovered, in_git, has_git_commit, commit_sha

    discovered_fallback: list[str] = []
    for dirpath, dirnames, filenames in os.walk(repo_root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_VENDOR_DIRS)
        base_dir = Path(dirpath)
        for fname in sorted(filenames):
            candidate = base_dir / fname
            if not candidate.is_file() or not _is_inside_repo(repo_root, candidate):
                continue
            rel_posix = candidate.relative_to(repo_root).as_posix()
            discovered_fallback.append(rel_posix)
    discovered_fallback.sort()
    return discovered_fallback, False, False, "0000000"


def _classify_language(rel_path: str) -> tuple[str, str] | None:
    path_obj = Path(rel_path)
    name = path_obj.name
    if name in _FILENAME_LANGUAGE_MAP:
        return _FILENAME_LANGUAGE_MAP[name], name
    suffix = path_obj.suffix.lower()
    if suffix in _EXTENSION_LANGUAGE_MAP:
        return _EXTENSION_LANGUAGE_MAP[suffix], suffix
    if suffix and not name.startswith("."):
        return f"Other ({suffix})", suffix
    return None


def _inspect_file_lines(file_path: Path) -> tuple[bool, int]:
    """Return `(is_binary, line_count)` matching `verify_code_wiki_links._count_lines`."""
    try:
        raw = file_path.read_bytes()
    except OSError:
        return True, 0
    if b"\x00" in raw:
        return True, 0
    text = raw.decode("utf-8", errors="replace")
    return False, len(text.splitlines())


def _is_existing_doc(rel_path: str) -> bool:
    if rel_path == ".code-wiki.json":
        return True
    p = Path(rel_path)
    if p.name.startswith("README") and p.suffix.lower() == ".md":
        return True
    if rel_path.startswith("docs/") and p.suffix.lower() in {".md", ".mmd", ".json"}:
        return True
    return False


def _is_test_path(rel_path: str) -> bool:
    p = Path(rel_path)
    parts = p.parts
    if any(seg.lower() in _TEST_DIR_SEGMENTS for seg in parts[:-1]):
        return True
    name_lower = p.name.lower()
    stem_lower = p.stem.lower()
    if name_lower.startswith("test_"):
        return True
    return stem_lower.endswith(("_test", ".test", ".spec"))


def _score_source_candidate(
    rel_path: str, *, is_binary: bool, line_count: int
) -> tuple[int, str, bool] | None:
    """Return `(score, category, is_test)` or None if non-source/doc/config."""
    if is_binary:
        return None
    p = Path(rel_path)
    name = p.name
    if name.startswith(".") or name in _SKIP_ENTRYPOINT_NAMES:
        return None
    if rel_path.startswith("docs/"):
        return None
    suffix = p.suffix.lower()
    if suffix in {".md", ".mdx", ".mmd", ".lock", ".sum", ".txt"}:
        return None

    is_sym = supports_symbol_indexing(p)
    is_test = _is_test_path(rel_path)
    if is_test:
        return (20, "test", True) if is_sym else None

    parts = p.parts
    dir_parts_lower = {seg.lower() for seg in parts[:-1]}
    stem_lower = p.stem.lower()

    if (
        (len(parts) >= 3 and parts[0] == "cmd" and name == "main.go")
        or rel_path in {"src/main.rs", "src/lib.rs", "main.rs", "lib.rs", "run.py", "action.yml", "action.yaml"}
        or (len(parts) >= 2 and parts[-2] == "src" and name in {"main.rs", "lib.rs"})
    ):
        return (100, "entrypoint", False)

    if stem_lower in {"main", "app", "server", "cli", "code_wiki"} and (
        is_sym or suffix in {".sh", ".yml", ".yaml"}
    ):
        bonus = 3 if len(parts) <= 2 else 0
        return (95 + bonus, "entrypoint", False)

    if stem_lower == "index" and is_sym:
        bonus = 3 if len(parts) <= 2 else 0
        return (88 + bonus, "entrypoint", False)

    if (
        ("app" in dir_parts_lower or "pages" in dir_parts_lower)
        and stem_lower in {"page", "route", "layout"}
        and is_sym
    ):
        return (85, "route", False)

    if (
        (dir_parts_lower & _ROUTE_SEGMENTS or stem_lower in _ROUTE_SEGMENTS)
        and is_sym
    ):
        return (82, "route", False)

    if (dir_parts_lower & _DOMAIN_SEGMENTS) and is_sym:
        return (75, "domain", False)

    if is_sym:
        if stem_lower == "__init__":
            return (40, "source", False) if line_count > 0 else None
        return (55, "source", False)

    if suffix == ".sh" and len(parts) <= 2:
        return (60, "entrypoint", False)

    return None


def _format_anchor(start_line: int, end_line: int) -> str:
    return f"L{start_line}" if start_line == end_line else f"L{start_line}-L{end_line}"


def _extract_file_symbol_entries(
    file_path: Path, max_lines: int, cache: dict[Path, SymbolIndex]
) -> list[dict[str, Any]]:
    if max_lines < 1 or not supports_symbol_indexing(file_path):
        return []
    sym_idx = load_file_symbols(file_path, cache)
    if sym_idx.parse_error is not None:
        return []

    entries: list[dict[str, Any]] = []
    for sym_name, spans in sym_idx.symbols.items():
        for start_line, end_line in spans:
            if 1 <= start_line <= end_line <= max_lines:
                entries.append(
                    {
                        "name": sym_name,
                        "start_line": start_line,
                        "end_line": end_line,
                        "anchor": _format_anchor(start_line, end_line),
                    }
                )
    entries.sort(
        key=lambda item: (
            item["start_line"],
            -(item["end_line"] - item["start_line"]),
            item["name"],
        )
    )
    return entries


def _dedupe_display_symbols(entries: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Prefer qualified `Type::method` / `Class.method` over bare `method` on identical spans."""
    by_span: dict[tuple[int, int], list[dict[str, Any]]] = {}
    span_order: list[tuple[int, int]] = []
    for item in entries:
        span = (int(item["start_line"]), int(item["end_line"]))
        if span not in by_span:
            by_span[span] = []
            span_order.append(span)
        by_span[span].append(item)

    deduped: list[dict[str, Any]] = []
    for span in span_order:
        group = by_span[span]
        group_sorted = sorted(
            group,
            key=lambda item: (
                0 if "::" in item["name"] else (1 if "." in item["name"] else 2),
                -len(item["name"]),
                item["name"],
            ),
        )
        deduped.append(group_sorted[0])
    return deduped


def scan_repository(repo_root: Path, *, max_files: int = 40) -> dict[str, Any]:
    """Scan `repo_root` for language stats, module topology, entrypoints, and `#L` symbols."""
    root = repo_root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository root directory not found: {repo_root}")

    capped_max = max(0, int(max_files))
    rel_files, in_git, has_git_commit, commit_sha = _discover_repo_files(root)

    lang_stats: dict[str, dict[str, Any]] = {}
    dir_stats: dict[str, dict[str, int]] = {}
    existing_docs: list[str] = []
    file_meta: dict[str, tuple[bool, int, str]] = {}

    for rel_path in rel_files:
        full_path = root / rel_path
        is_binary, line_count = _inspect_file_lines(full_path)
        classified = _classify_language(rel_path)
        lang_label = classified[0] if classified is not None else "Other"
        file_meta[rel_path] = (is_binary, line_count, lang_label)

        if classified is not None:
            lang_name, ext_token = classified
            bucket = lang_stats.setdefault(
                lang_name,
                {"language": lang_name, "extensions": set(), "files": 0, "lines": 0},
            )
            bucket["extensions"].add(ext_token)
            bucket["files"] += 1
            bucket["lines"] += line_count

        parts = Path(rel_path).parts
        if len(parts) > 1:
            top_dir = parts[0]
            if not top_dir.startswith(".") and top_dir not in EXCLUDED_VENDOR_DIRS:
                d_bucket = dir_stats.setdefault(top_dir, {"files": 0, "lines": 0})
                d_bucket["files"] += 1
                d_bucket["lines"] += line_count

        if _is_existing_doc(rel_path):
            existing_docs.append(rel_path)

    # Include non-ignored empty top-level directories (e.g. freshly scaffolded modules)
    for child in sorted(root.iterdir(), key=lambda p: p.name):
        if not child.is_dir() or child.is_symlink():
            continue
        if child.name.startswith(".") or child.name in EXCLUDED_VENDOR_DIRS:
            continue
        if child.name in dir_stats:
            continue
        if in_git and _is_git_ignored(root, child.name):
            continue
        dir_stats[child.name] = {"files": 0, "lines": 0}

    languages = [
        {
            "language": item["language"],
            "extensions": sorted(item["extensions"]),
            "files": item["files"],
            "lines": item["lines"],
        }
        for item in sorted(
            lang_stats.values(),
            key=lambda entry: (-entry["files"], -entry["lines"], entry["language"]),
        )
    ]

    top_directories = [
        {
            "path": dir_name,
            "files": stats["files"],
            "lines": stats["lines"],
        }
        for dir_name, stats in sorted(
            dir_stats.items(),
            key=lambda pair: (-pair[1]["files"], -pair[1]["lines"], pair[0]),
        )
    ]

    non_test_candidates: list[tuple[int, str, str]] = []
    test_candidates: list[tuple[int, str, str]] = []
    for rel_path in rel_files:
        is_binary, line_count, _ = file_meta[rel_path]
        scored = _score_source_candidate(
            rel_path, is_binary=is_binary, line_count=line_count
        )
        if scored is None:
            continue
        score, category, is_test = scored
        if is_test:
            test_candidates.append((score, rel_path, category))
        else:
            non_test_candidates.append((score, rel_path, category))

    non_test_candidates.sort(key=lambda item: (-item[0], item[1]))
    test_candidates.sort(key=lambda item: (-item[0], item[1]))

    ranked_for_entrypoints = (
        non_test_candidates if non_test_candidates else test_candidates
    )
    ranked_for_symbols = [*non_test_candidates, *test_candidates]

    sym_cache: dict[Path, SymbolIndex] = {}
    symbol_map: dict[str, list[dict[str, Any]]] = {}
    indexed_count = 0
    for _, rel_path, _ in ranked_for_symbols:
        if indexed_count >= capped_max:
            break
        full_path = root / rel_path
        if not supports_symbol_indexing(full_path):
            continue
        _, line_count, _ = file_meta[rel_path]
        symbol_map[rel_path] = _extract_file_symbol_entries(
            full_path, line_count, sym_cache
        )
        indexed_count += 1

    entrypoints: list[dict[str, Any]] = []
    for score, rel_path, category in ranked_for_entrypoints[: max(capped_max, 20)]:
        full_path = root / rel_path
        _, line_count, lang_label = file_meta[rel_path]
        raw_syms = symbol_map.get(rel_path, [])
        parse_error = (
            load_file_symbols(full_path, sym_cache).parse_error
            if supports_symbol_indexing(full_path)
            else None
        )
        ep_entry: dict[str, Any] = {
            "path": rel_path,
            "category": category,
            "language": lang_label,
            "score": score,
            "lines": line_count,
            "symbols": _dedupe_display_symbols(raw_syms),
        }
        if parse_error is not None:
            ep_entry["parse_error"] = parse_error
        entrypoints.append(ep_entry)

    return {
        "repo_name": root.name or "repository",
        "commit_sha": commit_sha,
        "has_git_commit": has_git_commit,
        "total_files": len(rel_files),
        "languages": languages,
        "top_directories": top_directories,
        "existing_docs": sorted(existing_docs),
        "entrypoints": entrypoints,
        "symbol_map": symbol_map,
    }


def format_scan_markdown(report: dict[str, Any]) -> str:
    """Format `scan_repository` output into an agent-ready Code Wiki Repository Blueprint."""
    repo_name = str(report.get("repo_name") or "repository")
    commit_sha = str(report.get("commit_sha") or "0000000")
    has_git = bool(report.get("has_git_commit"))
    total_files = int(report.get("total_files") or 0)
    languages: Sequence[dict[str, Any]] = report.get("languages") or []
    top_dirs: Sequence[dict[str, Any]] = report.get("top_directories") or []
    existing_docs: Sequence[str] = report.get("existing_docs") or []
    entrypoints: Sequence[dict[str, Any]] = report.get("entrypoints") or []
    symbol_map: dict[str, list[dict[str, Any]]] = report.get("symbol_map") or {}

    commit_note = "Git HEAD" if has_git else "placeholder (no Git commit)"
    lines: list[str] = [
        f"# Code Wiki Repository Blueprint: `{repo_name}`",
        "",
        f"- **Baseline Commit**: `{commit_sha}` ({commit_note})",
        f"- **Total Discovered Files**: `{total_files}`",
        "",
        "## 1. Language Breakdown",
        "",
    ]

    if languages:
        lines.append("| Language | Extensions | Files | Lines |")
        lines.append("| --- | --- | ---: | ---: |")
        for item in languages:
            exts = ", ".join(f"`{e}`" for e in (item.get("extensions") or []))
            lines.append(
                f"| {item['language']} | {exts or '-'} | {item['files']} | {item['lines']} |"
            )
    else:
        lines.append("_No classified source files discovered._")

    lines.extend(["", "## 2. Top-Level Directories", ""])
    if top_dirs:
        for d in top_dirs:
            lines.append(
                f"- `{d['path']}/` — {d['files']} file(s), {d['lines']} line(s)"
            )
    else:
        lines.append("_No top-level subdirectories discovered._")

    lines.extend(["", "## 3. Existing Documentation", ""])
    if existing_docs:
        for doc in existing_docs:
            lines.append(f"- `{doc}`")
    else:
        lines.append("_No existing Code Wiki or README files detected._")

    lines.extend(["", "## 4. Ranked Entrypoints & Architectural Anchors", ""])
    if entrypoints:
        for ep in entrypoints:
            lines.append(
                f"- **{ep['category']}** — `{ep['path']}` ({ep['language']}, {ep['lines']} lines, score {ep['score']})"
            )
    else:
        lines.append("_No source entrypoints discovered._")

    lines.extend(["", "## 5. Symbol Map (`#L` Anchors)", ""])
    rendered_any_symbols = False
    for rel_path, raw_syms in symbol_map.items():
        display_syms = _dedupe_display_symbols(raw_syms)
        if not display_syms:
            continue
        rendered_any_symbols = True
        lines.append(f"### `{rel_path}`")
        for sym in display_syms:
            lines.append(
                f"- `{sym['name']}`: `{rel_path}#{sym['anchor']}` (`\"symbol:{sym['name']}\"`)"
            )
        lines.append("")

    if not rendered_any_symbols:
        lines.append("_No indexable symbols extracted._")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _quote_mermaid_label(label: str) -> str:
    cleaned = label.replace("\r", " ").replace("\n", " ").strip() or "root"
    escaped = (
        cleaned.replace("&", "&amp;")
        .replace("\\", "&#92;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return f'["{escaped}"]'


def _escape_markdown_label(text: str) -> str:
    sanitized = text.replace("`", "'")
    depth = 0
    balanced = True
    for ch in sanitized:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth < 0:
                balanced = False
                break
    if depth != 0:
        balanced = False
    if balanced:
        return sanitized
    return sanitized.replace("[", r"\[").replace("]", r"\]")


def _neutralize_machine_path_false_positive(dest: str) -> str:
    def _encode_lead(match: Any) -> str:
        seg = str(match.group(0))
        if seg.startswith("/") and len(seg) > 2:
            return f"/%{ord(seg[1]):02X}{seg[2:]}"
        return seg

    return MACHINE_PATH_RE.sub(_encode_lead, dest)


def _format_doc_relative_link(
    rel_path: str,
    *,
    anchor: str | None,
    symbol_name: str | None,
) -> str:
    encoded_rel = (
        rel_path.replace("%", "%25")
        .replace("#", "%23")
        .replace("<", "%3C")
        .replace(">", "%3E")
    )
    dest = f"../{encoded_rel}"
    raw_label = rel_path
    if MACHINE_PATH_RE.search(dest) or MACHINE_PATH_RE.search(f"/{rel_path}"):
        dest = _neutralize_machine_path_false_positive(dest)
        raw_label = Path(rel_path).name

    if anchor:
        dest = f"{dest}#{anchor}"
    if any(ch in dest for ch in (" ", "\t", "(", ")")):
        dest_part = f"<{dest}>"
    else:
        dest_part = dest

    title_part = ""
    if (
        symbol_name
        and anchor
        and "," not in symbol_name
        and '"' not in symbol_name
    ):
        title_part = f' "symbol:{symbol_name}"'

    label = _escape_markdown_label(raw_label)
    return f"[{label}]({dest_part}{title_part})"


def _pick_primary_symbol(symbols: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    if not symbols:
        return None
    for item in symbols:
        if item.get("name") == "main":
            return item
    return symbols[0]


def _render_initial_architecture_md(report: dict[str, Any], *, today: str) -> str:
    repo_name = str(report.get("repo_name") or "repository")
    commit_sha = str(report.get("commit_sha") or "0000000")
    top_dirs: Sequence[dict[str, Any]] = [
        d for d in (report.get("top_directories") or []) if d.get("path") != "docs"
    ]
    entrypoints: Sequence[dict[str, Any]] = [
        ep
        for ep in (report.get("entrypoints") or [])
        if ep.get("parse_error") is None
    ]

    mermaid_lines = [
        "```mermaid",
        "flowchart TB",
        f"    Root{_quote_mermaid_label(repo_name)}",
    ]
    if top_dirs:
        for idx, d in enumerate(top_dirs[:12], start=1):
            node_id = f"Dir{idx}"
            mermaid_lines.append(f"    {node_id}{_quote_mermaid_label(str(d['path']))}")
            mermaid_lines.append(f"    Root --> {node_id}")
    else:
        mermaid_lines.append(f"    Docs{_quote_mermaid_label('docs/architecture.md')}")
        mermaid_lines.append("    Root --> Docs")
    mermaid_lines.append("```")

    entrypoint_lines: list[str] = []
    for ep in entrypoints[:15]:
        rel_path = str(ep["path"])
        line_count = int(ep.get("lines") or 0)
        category = str(ep.get("category") or "source")
        primary_sym = _pick_primary_symbol(ep.get("symbols") or [])
        if primary_sym is not None:
            link_md = _format_doc_relative_link(
                rel_path,
                anchor=str(primary_sym["anchor"]),
                symbol_name=str(primary_sym["name"]),
            )
            entrypoint_lines.append(
                f"- **{category}** — {link_md} (`{primary_sym['name']}`)"
            )
        else:
            anchor = (
                _format_anchor(1, min(line_count, 50)) if line_count >= 1 else None
            )
            link_md = _format_doc_relative_link(
                rel_path, anchor=anchor, symbol_name=None
            )
            entrypoint_lines.append(f"- **{category}** — {link_md}")

    if not entrypoint_lines:
        entrypoint_lines.append(
            "_No source entrypoints discovered yet. Run `code_wiki.py scan` after adding source files to populate `#L` symbol anchors._"
        )

    sections = [
        f"# {repo_name} Architecture",
        "",
        f"> **Code Wiki Baseline**: Verified against commit `{commit_sha}` (Updated: `{today}`).",
        "",
        "This living architecture overview was bootstrapped by `code-wiki` and is validated via `.code-wiki.json`.",
        "",
        "---",
        "",
        "## 1. Repository Topology",
        "",
        *mermaid_lines,
        "",
        "---",
        "",
        "## 2. Key Source Entrypoints",
        "",
        *entrypoint_lines,
        "",
    ]
    return "\n".join(sections)


def init_code_wiki(repo_root: Path, *, force: bool = False) -> list[Path]:
    """Bootstrap `.code-wiki.json` and `docs/architecture.md` with self-verification."""
    root = repo_root.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Repository root directory not found: {repo_root}")

    config_file = root / ".code-wiki.json"
    arch_file = root / "docs" / "architecture.md"

    existing = [
        rel
        for rel, path in (
            (".code-wiki.json", config_file),
            ("docs/architecture.md", arch_file),
        )
        if path.exists()
    ]
    if existing and not force:
        raise FileExistsError(
            f"Refusing to overwrite existing Code Wiki file(s) without --force: {', '.join(existing)}"
        )

    report = scan_repository(root)
    existing_doc_set = set(report.get("existing_docs") or [])
    readme_candidates = sorted(
        (
            p
            for p in root.glob("README*.md")
            if p.is_file()
            and _is_inside_repo(root, p)
            and p.name in existing_doc_set
        ),
        key=lambda p: p.name,
    )
    today = datetime.date.today().isoformat()

    arch_file.parent.mkdir(parents=True, exist_ok=True)
    arch_file.write_text(
        _render_initial_architecture_md(report, today=today),
        encoding="utf-8",
    )

    base_support_globs = [
        "docs/flows/README*.md",
        "docs/flows/diagrams/*.mmd",
        "docs/flows/codemaps/*.json",
    ]
    base_config = {
        "core_pages": [
            "docs/architecture.md",
            "docs/flows/[0-9][0-9]-*.md",
        ],
        "support_files": list(base_support_globs),
        "forbidden_patterns": [],
    }
    config_file.write_text(
        json.dumps(base_config, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    validated_readmes: list[str] = []
    for readme in readme_candidates:
        readme_violations = verify_paths(root, [readme], skip_git_check=True)
        if not readme_violations:
            validated_readmes.append(readme.name)
        else:
            first = readme_violations[0]
            print(
                f"ℹ️ Skipping {readme.name} from .code-wiki.json support_files "
                f"({len(readme_violations)} pre-existing issue(s), e.g. [{first.rule}] line {first.line})"
            )

    if validated_readmes:
        final_config = {
            "core_pages": base_config["core_pages"],
            "support_files": [*validated_readmes, *base_support_globs],
            "forbidden_patterns": [],
        }
        config_file.write_text(
            json.dumps(final_config, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    violations = verify_paths(
        root,
        skip_git_check=(not bool(report["has_git_commit"])),
    )
    if violations:
        summary = "; ".join(
            f"{v.path}:{v.line} [{v.rule}] {v.message}" for v in violations
        )
        raise RuntimeError(
            f"Post-init Code Wiki self-verification failed ({len(violations)} violation(s)): {summary}"
        )

    return [config_file, arch_file]


def run_scan_cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="code_wiki.py scan",
        description="Scan a repository to produce a multi-language Code Wiki blueprint.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Target repository root directory (defaults to current working directory)",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format: markdown (default) or json",
    )
    parser.add_argument(
        "--max-files",
        type=int,
        default=40,
        help="Maximum ranked source files to index for symbols (default: 40)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional output file path (writes to stdout when omitted)",
    )
    args = parser.parse_args(argv)

    try:
        report = scan_repository(args.root, max_files=args.max_files)
    except FileNotFoundError as exc:
        print(f"❌ {exc}", file=sys.stderr)
        return 1

    if args.format == "json":
        rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    else:
        rendered = format_scan_markdown(report)

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered, encoding="utf-8")
    else:
        sys.stdout.write(rendered)
    return 0


def run_init_cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="code_wiki.py init",
        description="Bootstrap .code-wiki.json and a self-verified docs/architecture.md skeleton.",
    )
    parser.add_argument(
        "--root",
        type=Path,
        default=Path.cwd(),
        help="Target repository root directory (defaults to current working directory)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite existing .code-wiki.json and docs/architecture.md",
    )
    args = parser.parse_args(argv)

    try:
        init_code_wiki(args.root, force=args.force)
    except (FileExistsError, FileNotFoundError, RuntimeError) as exc:
        print(f"❌ {exc}")
        return 1

    print(
        "✅ Initialized Code Wiki (.code-wiki.json, docs/architecture.md) — self-verification passed (0 violations)"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = argparse.ArgumentParser(
        description="Cold-start repository scanner and Code Wiki skeleton initializer."
    )
    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser(
        "scan",
        help="Scan repository languages, top-level modules, entrypoints, and #L symbol spans",
    )
    subparsers.add_parser(
        "init",
        help="Bootstrap .code-wiki.json and docs/architecture.md",
    )

    if not args_list:
        parser.print_help()
        return 2
    if args_list[0] in ("-h", "--help"):
        parser.print_help()
        return 0
    if args_list[0] == "scan":
        return run_scan_cli(args_list[1:])
    if args_list[0] == "init":
        return run_init_cli(args_list[1:])

    parser.parse_args(args_list)
    return 2


if __name__ == "__main__":
    sys.exit(main())
