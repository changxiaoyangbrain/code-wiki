#!/usr/bin/env python3
"""Unified zero-dependency CLI for Code Wiki v0.3.0 (verify | scan | init | sync | impact | export)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable, Sequence

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import anchor_sync  # noqa: E402
import repo_scanner  # noqa: E402
import verify_code_wiki_links  # noqa: E402
import wiki_portal  # noqa: E402

VERSION = "0.3.0"


def build_parser() -> argparse.ArgumentParser:
    raw_prog = Path(sys.argv[0]).name if sys.argv and sys.argv[0] else ""
    prog_name = raw_prog if raw_prog in ("code-wiki", "code_wiki.py") else "code-wiki"
    parser = argparse.ArgumentParser(
        prog=prog_name,
        description=(
            "Unified zero-dependency CLI for Code Wiki living documentation "
            "(verify, scan, init, sync, impact, export)."
        ),
    )
    parser.add_argument(
        "-V",
        "--version",
        action="version",
        version=f"code-wiki {VERSION}",
    )
    subparsers = parser.add_subparsers(
        dest="command",
        metavar="{verify,scan,init,sync,impact,export}",
    )
    subparsers.add_parser(
        "verify",
        help="Validate links, #L line anchors, multi-language symbol spans, Mermaid syntax, Codemaps, and git drift",
    )
    subparsers.add_parser(
        "scan",
        help="Scan repository languages, top-level modules, entrypoints, and #L symbol spans",
    )
    subparsers.add_parser(
        "init",
        help="Bootstrap .code-wiki.json and a self-verified docs/architecture.md skeleton",
    )
    subparsers.add_parser(
        "sync",
        help="Auto-calibrate drifted Markdown #L line anchors and Codemap JSON lineNumber symbol bindings",
    )
    subparsers.add_parser(
        "impact",
        help="Trace modified source files or git ranges back to impacted living documents",
    )
    subparsers.add_parser(
        "export",
        help="Export a single-file, zero-XSS interactive HTML Code Wiki portal",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()

    if not args_list:
        parser.print_help()
        return 2
    if args_list[0] in ("-h", "--help"):
        parser.print_help()
        return 0
    if args_list[0] in ("-V", "--version"):
        print(f"code-wiki {VERSION}")
        return 0

    dispatch: dict[str, Callable[[Sequence[str] | None], int]] = {
        "verify": verify_code_wiki_links.main,
        "scan": repo_scanner.run_scan_cli,
        "init": repo_scanner.run_init_cli,
        "sync": anchor_sync.run_sync_cli,
        "impact": wiki_portal.run_impact_cli,
        "export": wiki_portal.run_export_cli,
    }
    handler = dispatch.get(args_list[0])
    if handler is not None:
        return handler(args_list[1:])

    parser.parse_args(args_list)
    return 2


if __name__ == "__main__":
    sys.exit(main())
