#!/usr/bin/env python3
"""Unit and security tests for Code Wiki Reverse Impact Analyzer & HTML Portal (`wiki_portal.py`)."""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "code-wiki" / "scripts"
PORTAL_SCRIPT = SCRIPTS_DIR / "wiki_portal.py"


def _load_wiki_portal():
    scripts_str = str(SCRIPTS_DIR)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    if "wiki_portal" in sys.modules:
        return importlib.reload(sys.modules["wiki_portal"])
    return importlib.import_module("wiki_portal")


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return proc.stdout.strip()


def _init_git_repo(root: Path) -> None:
    _git(root, "init")
    _git(root, "config", "user.email", "ci@example.com")
    _git(root, "config", "user.name", "CI Runner")


def _extract_portal_json_raw(html_text: str) -> str:
    match = re.search(
        r'<script\s+id="code-wiki-data"\s+type="application/json">\s*(.*?)\s*</script>',
        html_text,
        flags=re.DOTALL,
    )
    assert match is not None, "Missing <script id=\"code-wiki-data\" type=\"application/json\"> block"
    return match.group(1)


def test_xref_and_impact_partition_intra_wiki_links_and_handle_git_ranges(
    tmp_path: Path,
) -> None:
    wp = _load_wiki_portal()

    repo = tmp_path / "impact_repo"
    (repo / "docs" / "flows" / "diagrams").mkdir(parents=True)
    (repo / "docs" / "flows" / "codemaps").mkdir(parents=True)
    (repo / "src" / "orders").mkdir(parents=True)
    (repo / "src" / "api").mkdir(parents=True)

    (repo / ".code-wiki.json").write_text(
        json.dumps(
            {
                "core_pages": [
                    "docs/architecture.md",
                    "docs/flows/01-flow.md",
                ],
                "support_files": [
                    "README.md",
                    "docs/flows/diagrams/*.mmd",
                    "docs/flows/codemaps/*.json",
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    (repo / "src" / "orders" / "service.py").write_text(
        "MAX_BATCH = 20\n\n\n"
        "class OrderService:\n"
        "    def create_order(self) -> bool:\n"
        "        return True\n",
        encoding="utf-8",
    )
    (repo / "src" / "api" / "router.ts").write_text(
        "export async function handleOrderRequest(id: string): Promise<boolean> {\n"
        "  return Boolean(id);\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "orders" / "unreferenced.py").write_text(
        "def unused_helper() -> int:\n    return 0\n",
        encoding="utf-8",
    )

    (repo / "docs" / "flows" / "diagrams" / "01-flow.mmd").write_text(
        "flowchart TD\n  Router --> OrderService\n",
        encoding="utf-8",
    )
    (repo / "README.md").write_text(
        "# Demo Service\n\n"
        "- Architecture: [System Architecture](docs/architecture.md)\n"
        "- Flow 01: [Order Flow](docs/flows/01-flow.md#execution-steps)\n"
        "- Constants: [`MAX_BATCH`](src/orders/service.py#L1)\n",
        encoding="utf-8",
    )
    (repo / "docs" / "architecture.md").write_text(
        "# System Architecture\n\n"
        "> **Code Wiki Baseline**: Verified against commit `1234abc` (Updated: `2026-12-30`).\n\n"
        "```mermaid\nflowchart LR\n  API --> Service\n```\n\n"
        "## Core Order Engine\n\n"
        '- Order creation: [service.py](../src/orders/service.py#L4-L6 "symbol:OrderService.create_order")\n\n'
        "```markdown\n"
        "- Ignored fenced link: [fake](../src/orders/unreferenced.py#L1-L2)\n"
        "```\n\n"
        "## HTTP Gateway\n\n"
        "- Handler: [`handleOrderRequest`](../src/api/router.ts#L1-L3)\n",
        encoding="utf-8",
    )
    (repo / "docs" / "flows" / "01-flow.md").write_text(
        "# Flow 01: Order Submission\n\n"
        "> **Code Wiki Baseline**: Verified against commit `1234abc` (Updated: `2026-12-30`).\n\n"
        "```mermaid\nsequenceDiagram\n  API->>Service: create_order()\n```\n\n"
        "## Execution Steps\n\n"
        "- Standalone diagram: [01-flow.mmd](./diagrams/01-flow.mmd)\n"
        "- Codemap JSON: [01-flow.json](./codemaps/01-flow.json)\n"
        "- Service method: [service.py](../../src/orders/service.py#L5-L6)\n",
        encoding="utf-8",
    )
    (repo / "docs" / "flows" / "codemaps" / "01-flow.json").write_text(
        json.dumps(
            {
                "title": "Order Submission Trace",
                "id": "order_submission",
                "traces": [
                    {
                        "id": 1,
                        "title": "Gateway to Service",
                        "locations": [
                            {
                                "id": "1a",
                                "path": "src/api/router.ts",
                                "lineNumber": 2,
                                "symbol": "handleOrderRequest",
                            },
                            {
                                "id": "1b",
                                "path": "src/orders/service.py",
                                "lineNumber": 5,
                                "symbol": "OrderService.create_order",
                            },
                        ],
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    xref = wp.build_wiki_xref(repo)
    assert isinstance(xref, wp.WikiXref)

    # Intra-wiki links must be partitioned into intra_wiki_links and excluded from by_source
    assert "docs/architecture.md" not in xref.by_source
    assert "docs/flows/01-flow.md" not in xref.by_source
    assert "docs/flows/diagrams/01-flow.mmd" not in xref.by_source
    assert "docs/flows/codemaps/01-flow.json" not in xref.by_source
    assert "src/orders/unreferenced.py" not in xref.by_source

    assert "docs/architecture.md" in xref.intra_wiki_links.get("README.md", [])
    assert "docs/flows/01-flow.md" in xref.intra_wiki_links.get("README.md", [])
    assert "docs/flows/diagrams/01-flow.mmd" in xref.intra_wiki_links.get(
        "docs/flows/01-flow.md", []
    )
    assert "docs/flows/codemaps/01-flow.json" in xref.intra_wiki_links.get(
        "docs/flows/01-flow.md", []
    )

    # Verify exact section headings, line spans, symbols, and Codemap references
    arch_refs = xref.by_doc["docs/architecture.md"]
    assert len(arch_refs) == 2
    assert arch_refs[0].section == "Core Order Engine"
    assert arch_refs[0].source_path == "src/orders/service.py"
    assert (arch_refs[0].start_line, arch_refs[0].end_line) == (4, 6)
    assert arch_refs[0].symbols == ("OrderService.create_order",)

    assert arch_refs[1].section == "HTTP Gateway"
    assert arch_refs[1].source_path == "src/api/router.ts"
    assert (arch_refs[1].start_line, arch_refs[1].end_line) == (1, 3)
    assert "handleOrderRequest" in arch_refs[1].symbols

    cm_refs = xref.by_doc["docs/flows/codemaps/01-flow.json"]
    assert len(cm_refs) == 2
    assert {r.source_path for r in cm_refs} == {
        "src/api/router.ts",
        "src/orders/service.py",
    }
    cm_service_ref = next(r for r in cm_refs if r.source_path == "src/orders/service.py")
    assert (cm_service_ref.start_line, cm_service_ref.end_line) == (5, 5)
    assert cm_service_ref.symbols == ("OrderService.create_order",)

    # Direct analyze_impact API supports relative and absolute paths
    direct_impacts = wp.analyze_impact(
        repo, changed_files=[str(repo / "src" / "api" / "router.ts")]
    )
    assert {r.doc_path for r in direct_impacts} == {
        "docs/architecture.md",
        "docs/flows/codemaps/01-flow.json",
    }

    # Test single-commit repo first for degenerate/zero-SHA range when HEAD~1 does NOT exist
    _init_git_repo(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "c1: initial seed")
    c1 = _git(repo, "rev-parse", "HEAD")

    out_buf, err_buf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        rc_single_degen = wp.run_impact_cli(
            ["--root", str(repo), "--git-range", "...", "--fail-on-impact"]
        )
    assert rc_single_degen == 0

    # Commit 2: modify router.ts
    (repo / "src" / "api" / "router.ts").write_text(
        "export async function handleOrderRequest(id: string): Promise<boolean> {\n"
        "  return id.length > 0;\n"
        "}\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "c2: update router")
    c2 = _git(repo, "rev-parse", "HEAD")

    # Commit 3: modify service.py
    (repo / "src" / "orders" / "service.py").write_text(
        "MAX_BATCH = 20\n\n\n"
        "class OrderService:\n"
        "    def create_order(self) -> bool:\n"
        "        return bool(1)\n",
        encoding="utf-8",
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "c3: update order service")
    c3 = _git(repo, "rev-parse", "HEAD")

    # 2-dot range c1..c2 + --format json
    json_out = io.StringIO()
    with contextlib.redirect_stdout(json_out):
        rc_two_dot = wp.run_impact_cli(
            [
                "--root",
                str(repo),
                "--git-range",
                f"{c1}..{c2}",
                "--format",
                "json",
            ]
        )
    assert rc_two_dot == 0
    parsed_two_dot = json.loads(json_out.getvalue())
    assert {item["doc_path"] for item in parsed_two_dot["impacts"]} == {
        "docs/architecture.md",
        "docs/flows/codemaps/01-flow.json",
    }

    # 3-dot range c2...c3 + --format markdown + --fail-on-impact -> exit 1
    md_out = io.StringIO()
    with contextlib.redirect_stdout(md_out):
        rc_three_dot = wp.run_impact_cli(
            [
                "--root",
                str(repo),
                "--git-range",
                f"{c2}...{c3}",
                "--format",
                "markdown",
                "--fail-on-impact",
            ]
        )
    assert rc_three_dot == 1
    md_report = md_out.getvalue()
    assert "|" in md_report
    assert "docs/architecture.md" in md_report
    assert "Core Order Engine" in md_report
    assert "docs/flows/01-flow.md" in md_report
    assert "docs/flows/codemaps/01-flow.json" in md_report
    assert "README.md" in md_report

    # Degenerate "..." and zero-SHA "0000000..HEAD" fall back to HEAD~1..HEAD without crashing
    for fallback_range in (
        "...",
        "..",
        "0000000..HEAD",
        f"{'0' * 40}...{c3}",
        "deadbeef9999999..HEAD",
    ):
        fb_out, fb_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(fb_out), contextlib.redirect_stderr(fb_err):
            rc_fb = wp.run_impact_cli(
                [
                    "--root",
                    str(repo),
                    "--git-range",
                    fallback_range,
                    "--format",
                    "json",
                ]
            )
        assert rc_fb == 0, f"Unexpected failure for range {fallback_range}: {fb_err.getvalue()}"
        fb_payload = json.loads(fb_out.getvalue())
        assert "src/orders/service.py" in {
            item["source_path"] for item in fb_payload["impacts"]
        }

    # --files with unreferenced file + --fail-on-impact -> exit 0
    txt_out = io.StringIO()
    with contextlib.redirect_stdout(txt_out):
        rc_clean = wp.run_impact_cli(
            [
                "--root",
                str(repo),
                "--files",
                "src/orders/unreferenced.py",
                "--format",
                "text",
                "--fail-on-impact",
            ]
        )
    assert rc_clean == 0

    # Default mode (no --files / --git-range): clean worktree inspects HEAD~1..HEAD; dirty worktree inspects modified file
    clean_wt_out = io.StringIO()
    with contextlib.redirect_stdout(clean_wt_out):
        rc_clean_wt = wp.run_impact_cli(["--root", str(repo), "--format", "json"])
    assert rc_clean_wt == 0
    assert "src/orders/service.py" in {
        item["source_path"] for item in json.loads(clean_wt_out.getvalue())["impacts"]
    }

    (repo / "src" / "api" / "router.ts").write_text(
        "export async function handleOrderRequest(id: string): Promise<boolean> {\n"
        "  return id.trim().length > 0;\n"
        "}\n",
        encoding="utf-8",
    )
    dirty_wt_out = io.StringIO()
    with contextlib.redirect_stdout(dirty_wt_out):
        rc_dirty_wt = wp.run_impact_cli(["--root", str(repo), "--format", "json"])
    assert rc_dirty_wt == 0
    assert {
        item["source_path"] for item in json.loads(dirty_wt_out.getvalue())["impacts"]
    } == {"src/api/router.ts"}

    # Missing explicit config_path and malformed .code-wiki.json must raise ValueError in library APIs
    for bad_call in (
        lambda: wp.build_wiki_xref(repo, config_path=Path("nonexistent-wiki.json")),
        lambda: wp.analyze_impact(
            repo,
            changed_files=["src/api/router.ts"],
            config_path=Path("nonexistent-wiki.json"),
        ),
    ):
        try:
            bad_call()
        except ValueError:
            pass
        else:
            raise AssertionError("Expected ValueError on missing explicit config_path")

    bad_cfg_repo = tmp_path / "bad_cfg_repo"
    bad_cfg_repo.mkdir()
    (bad_cfg_repo / ".code-wiki.json").write_text("{malformed json", encoding="utf-8")
    for bad_repo_call in (
        lambda: wp.build_wiki_xref(bad_cfg_repo),
        lambda: wp.analyze_impact(bad_cfg_repo, changed_files=["any.py"]),
    ):
        try:
            bad_repo_call()
        except ValueError:
            pass
        else:
            raise AssertionError("Expected ValueError on malformed .code-wiki.json")

    bad_cli_err = io.StringIO()
    with contextlib.redirect_stderr(bad_cli_err):
        assert wp.run_impact_cli(["--root", str(bad_cfg_repo)]) == 1


def test_export_html_prevents_script_breakout_and_xss_and_respects_embed_source_flag(
    tmp_path: Path,
) -> None:
    wp = _load_wiki_portal()

    repo = tmp_path / "secure_repo"
    (repo / "docs" / "flows" / "diagrams").mkdir(parents=True)
    (repo / "docs" / "flows" / "codemaps").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    vault_lines = [f"PADDING_LINE_{i} = {i}" for i in range(1, 55)]
    vault_lines[0] = 'FAR_AWAY_SECRET_LINE_1 = "never_referenced_span"'
    vault_lines[40] = "def unlock_vault() -> str:"
    vault_lines[41] = '    PROPRIETARY_CODE_LINE_42 = "top_secret"'
    vault_lines[42] = '    return "</script><script>alert(99)</script> __MERMAID_SCRIPT_TAG__"'
    (repo / "src" / "vault.py").write_text(
        "\n".join(vault_lines) + "\n", encoding="utf-8"
    )

    (repo / "docs" / "flows" / "diagrams" / "01-vault.mmd").write_text(
        'flowchart TD\n  Entry["Start </script> __MERMAID_SCRIPT_TAG__"] --> Vault\n',
        encoding="utf-8",
    )
    (repo / "docs" / "architecture.md").write_text(
        "# Vault Architecture\n\n"
        "> **Code Wiki Baseline**: Verified against commit `a1b2c3d` (Updated: `2026-12-30`).\n\n"
        "Breakout attempt: </script><script>alert(1)</script>\n\n"
        "Template placeholder tokens in prose: `__MERMAID_SCRIPT_TAG__` and `__PORTAL_DATA_JSON__`\n\n"
        "Raw HTML attempt: <img src=x onerror=alert(1)>\n\n"
        "Malicious links: [bad](javascript:alert(1)) and [bad2](DATA:text/html,<script>alert(2)</script>) "
        "and [bad3](vbscript:msgbox(1)) and [bad4](&#106;avascript&#58;alert(3))\n\n"
        "Safe external: [Example Docs](https://example.com/docs)\n\n"
        "```mermaid\n"
        "flowchart LR\n"
        '  Client["Client </script> Node"] --> Vault\n'
        "```\n\n"
        "## Security Core\n\n"
        "| Component | Anchor |\n"
        "| --- | --- |\n"
        '| Vault Unlock | [`unlock_vault`](../src/vault.py#L41-L43 "symbol:unlock_vault") |\n'
        "| Diagram | [01-vault.mmd](./flows/diagrams/01-vault.mmd) |\n",
        encoding="utf-8",
    )
    (repo / "docs" / "flows" / "codemaps" / "01-vault.json").write_text(
        json.dumps(
            {
                "title": "Vault Unlock </script> __MERMAID_SCRIPT_TAG__ Codemap",
                "id": "vault_codemap",
                "traces": [
                    {
                        "id": 1,
                        "title": "Unlock Step <img src=x onerror=alert(1)>",
                        "locations": [
                            {
                                "id": "1a",
                                "path": "src/vault.py",
                                "lineNumber": 42,
                                "symbol": "unlock_vault",
                            }
                        ],
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    # 1. Default export (embed_source=False) + no_cdn=True + placeholder token in --title
    default_out = tmp_path / "portal-default.html"
    tricky_title = "__PORTAL_DATA_JSON__ Vault Wiki </script><img src=x onerror=alert(1)>"
    returned_path = wp.export_html_portal(
        repo,
        default_out,
        title=tricky_title,
        no_cdn=True,
    )
    assert returned_path == default_out.resolve()
    html_default = default_out.read_text(encoding="utf-8")

    # Title placeholder must not expand into JSON payload inside <title> or <h1>
    assert "<title>__PORTAL_DATA_JSON__ Vault Wiki" in html_default

    # Zero proprietary source leakage by default
    assert "PROPRIETARY_CODE_LINE_42" not in html_default
    assert "FAR_AWAY_SECRET_LINE_1" not in html_default

    # Zero script breakout, zero raw XSS tags, zero dangerous schemes (including entity-obfuscated)
    assert "<script>alert(1)</script>" not in html_default
    assert "<script>alert(2)</script>" not in html_default
    assert "<script>alert(99)</script>" not in html_default
    assert "<img src=x onerror=" not in html_default
    assert "javascript:alert" not in html_default.lower()
    assert "avascript" not in html_default.lower()
    assert "vbscript:" not in html_default.lower()
    assert "data:text/html" not in html_default.lower()

    # Zero https:// external script tags when no_cdn=True
    script_srcs = re.findall(r"<script\b[^>]*\bsrc=[\"']([^\"']+)[\"']", html_default, flags=re.I)
    assert not any("https://" in src.lower() or "http://" in src.lower() for src in script_srcs)

    # Extracted JSON block must contain zero raw </script> and parse cleanly via json.loads
    json_raw_default = _extract_portal_json_raw(html_default)
    assert "</script>" not in json_raw_default.lower()
    assert r"<\/script>" in json_raw_default
    payload_default = json.loads(json_raw_default)
    assert payload_default["title"] == tricky_title
    assert payload_default["embed_source"] is False
    assert not payload_default.get("snippets")

    # Verify default CDN mode (no_cdn=False) also keeps __MERMAID_SCRIPT_TAG__ intact inside JSON
    cdn_out = tmp_path / "portal-cdn.html"
    wp.export_html_portal(repo, cdn_out, title="__MERMAID_SCRIPT_TAG__", no_cdn=False)
    html_cdn = cdn_out.read_text(encoding="utf-8")
    assert "<title>__MERMAID_SCRIPT_TAG__ &mdash; Code Wiki</title>" in html_cdn
    payload_cdn = json.loads(_extract_portal_json_raw(html_cdn))
    assert payload_cdn["title"] == "__MERMAID_SCRIPT_TAG__"
    assert "__MERMAID_SCRIPT_TAG__" in payload_cdn["codemaps"][0]["title"]

    # Verify required 3-column portal features exist
    assert "Living Docs" in html_default
    assert "Codemap Traces" in html_default
    assert "Reverse Source Index" in html_default

    # 2. Opt-in embed_source=True + local mermaid_js bundle (with __MERMAID_SCRIPT_TAG__ in source/docs)
    local_mermaid = tmp_path / "local-mermaid.min.js"
    local_mermaid.write_text(
        "window.__LOCAL_MERMAID_BUNDLE_LOADED__ = true;\n"
        'window.__MERMAID_CLOSING_TAG_GUARD__ = "</script>";\n',
        encoding="utf-8",
    )
    embedded_out = tmp_path / "portal-embedded.html"
    wp.export_html_portal(
        repo,
        embedded_out,
        embed_source=True,
        mermaid_js=str(local_mermaid),
    )
    html_embedded = embedded_out.read_text(encoding="utf-8")

    # Referenced #L41-L43 (±3 context lines -> L38..L46) IS embedded; unreferenced L1 is NOT
    assert "PROPRIETARY_CODE_LINE_42" in html_embedded
    assert "FAR_AWAY_SECRET_LINE_1" not in html_embedded
    assert "__LOCAL_MERMAID_BUNDLE_LOADED__" in html_embedded

    # Local bundle replaces external CDN script tag
    embedded_script_srcs = re.findall(
        r"<script\b[^>]*\bsrc=[\"']([^\"']+)[\"']", html_embedded, flags=re.I
    )
    assert embedded_script_srcs == []

    # JSON block still escapes </script> (even from embedded source line 43 + __MERMAID_SCRIPT_TAG__!) and parses cleanly
    json_raw_embedded = _extract_portal_json_raw(html_embedded)
    assert "</script>" not in json_raw_embedded.lower()
    payload_embedded = json.loads(json_raw_embedded)
    assert payload_embedded["embed_source"] is True
    assert payload_embedded["snippets"], "Expected embedded #L source snippets"
    snippet_text = "\n".join(
        ln["text"]
        for sn in payload_embedded["snippets"].values()
        for ln in sn["lines"]
    )
    assert "__MERMAID_SCRIPT_TAG__" in snippet_text

    # Missing local --mermaid-js bundle fails gracefully with exit code 1
    err_buf = io.StringIO()
    with contextlib.redirect_stderr(err_buf):
        rc_missing_mmd = wp.run_export_cli(
            [
                "--root",
                str(repo),
                "--output",
                str(tmp_path / "never-written.html"),
                "--mermaid-js",
                str(tmp_path / "does-not-exist.min.js"),
            ]
        )
    assert rc_missing_mmd == 1


def test_normalize_repo_url_strips_embedded_credentials_and_converts_ssh(
    tmp_path: Path,
) -> None:
    wp = _load_wiki_portal()

    assert (
        wp.normalize_repo_web_url(
            "https://oauth2:ghp_SECRET123456@github.com/acme/app.git"
        )
        == "https://github.com/acme/app"
    )
    assert (
        wp.normalize_repo_web_url("git@github.com:acme/app.git")
        == "https://github.com/acme/app"
    )
    assert (
        wp.normalize_repo_web_url("ssh://git@github.com/acme/app.git")
        == "https://github.com/acme/app"
    )
    assert (
        wp.normalize_repo_web_url("ssh://git@gitlab.example.com:2222/team/sub/app.git/")
        == "https://gitlab.example.com/team/sub/app"
    )
    assert (
        wp.normalize_repo_web_url(
            "https://x-access-token:tok_987654@github.com/acme/app/?token=leak#frag"
        )
        == "https://github.com/acme/app"
    )
    assert wp.normalize_repo_web_url(None) is None
    assert wp.normalize_repo_web_url("") is None
    assert wp.normalize_repo_web_url("/tmp/local-origin") is None
    assert wp.normalize_repo_web_url("file:///tmp/local-origin") is None

    # End-to-end auto-detected git origin remote & CLI execution from arbitrary CWD
    repo = tmp_path / "cred_repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "main.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    (repo / "docs" / "architecture.md").write_text(
        "# App Architecture\n\n"
        "> **Code Wiki Baseline**: commit `1234abc` (Updated: `2026-12-30`)\n\n"
        "```mermaid\nflowchart LR\n  A --> B\n```\n\n"
        "- Entry: [`run`](../src/main.py#L1-L2)\n",
        encoding="utf-8",
    )

    _init_git_repo(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    _git(
        repo,
        "remote",
        "add",
        "origin",
        "https://oauth2:ghp_SECRET123456@github.com/acme/app.git",
    )

    html_out = tmp_path / "exported-from-outside-cwd.html"
    outside_cwd = tmp_path / "outside_cwd"
    outside_cwd.mkdir()

    proc = subprocess.run(
        [
            sys.executable,
            str(PORTAL_SCRIPT),
            "export",
            "--root",
            str(repo),
            "--output",
            str(html_out),
            "--no-cdn",
        ],
        cwd=outside_cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    exported_text = html_out.read_text(encoding="utf-8")
    assert "https://github.com/acme/app" in exported_text
    assert "ghp_SECRET123456" not in exported_text
    assert "oauth2" not in exported_text

    payload = json.loads(_extract_portal_json_raw(exported_text))
    assert payload["repo_url"] == "https://github.com/acme/app"


def test_impact_detects_deleted_and_renamed_referenced_sources(
    tmp_path: Path,
) -> None:
    wp = _load_wiki_portal()

    repo = tmp_path / "rename_delete_repo"
    (repo / "docs" / "flows" / "codemaps").mkdir(parents=True)
    (repo / "src" / "orders").mkdir(parents=True)
    (repo / "src" / "api").mkdir(parents=True)

    (repo / ".code-wiki.json").write_text(
        json.dumps(
            {
                "core_pages": ["docs/architecture.md"],
                "support_files": ["docs/flows/codemaps/*.json"],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    (repo / "src" / "orders" / "service.py").write_text(
        "class OrderService:\n"
        "    def create_order(self) -> bool:\n"
        "        return True\n",
        encoding="utf-8",
    )
    (repo / "src" / "api" / "router.ts").write_text(
        "export function routeOrder(id: string): boolean {\n"
        "  return Boolean(id);\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "docs" / "architecture.md").write_text(
        "# Architecture\n\n"
        "> **Code Wiki Baseline**: Verified against commit `1234abc` (Updated: `2026-12-30`).\n\n"
        "```mermaid\nflowchart LR\n  API --> Orders\n```\n\n"
        "## Order Pipeline\n\n"
        '- Service: [service.py](../src/orders/service.py#L1-L3 "symbol:OrderService.create_order")\n'
        "- Router: [`routeOrder`](../src/api/router.ts#L1-L3)\n"
        "- Blocked scheme ignored: [xss](&#106;avascript&#58;alert(1))\n",
        encoding="utf-8",
    )
    (repo / "docs" / "flows" / "codemaps" / "01-orders.json").write_text(
        json.dumps(
            {
                "title": "Order Trace",
                "traces": [
                    {
                        "id": 1,
                        "title": "Route to Service",
                        "locations": [
                            {
                                "id": "1a",
                                "path": "src/api/router.ts",
                                "lineNumber": 1,
                                "symbol": "routeOrder",
                            },
                            {
                                "id": "1b",
                                "path": "src/orders/service.py",
                                "lineNumber": 2,
                                "symbol": "OrderService.create_order",
                            },
                        ],
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    _init_git_repo(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "c1: baseline")
    c1 = _git(repo, "rev-parse", "HEAD")

    # 1. Pure R100 file rename: `git mv src/api/router.ts src/api/v2_router.ts`
    _git(repo, "mv", "src/api/router.ts", "src/api/v2_router.ts")
    _git(repo, "commit", "-m", "c2: pure rename router.ts -> v2_router.ts")
    c2 = _git(repo, "rev-parse", "HEAD")

    ren_out = io.StringIO()
    with contextlib.redirect_stdout(ren_out):
        rc_ren = wp.run_impact_cli(
            ["--root", str(repo), "--git-range", f"{c1}..{c2}", "--format", "json"]
        )
    assert rc_ren == 0
    ren_payload = json.loads(ren_out.getvalue())
    assert "src/api/router.ts" in ren_payload["changed_files"]
    assert "src/api/v2_router.ts" in ren_payload["changed_files"]
    assert {item["doc_path"] for item in ren_payload["impacts"]} == {
        "docs/architecture.md",
        "docs/flows/codemaps/01-orders.json",
    }

    # 2. Referenced file deletion: `git rm src/orders/service.py`
    _git(repo, "rm", "src/orders/service.py")
    _git(repo, "commit", "-m", "c3: delete service.py")
    c3 = _git(repo, "rev-parse", "HEAD")

    del_out = io.StringIO()
    with contextlib.redirect_stdout(del_out):
        rc_del = wp.run_impact_cli(
            ["--root", str(repo), "--git-range", f"{c2}..{c3}", "--format", "json"]
        )
    assert rc_del == 0
    del_payload = json.loads(del_out.getvalue())
    assert {item["doc_path"] for item in del_payload["impacts"]} == {
        "docs/architecture.md",
        "docs/flows/codemaps/01-orders.json",
    }
    arch_del_impact = next(
        item
        for item in del_payload["impacts"]
        if item["doc_path"] == "docs/architecture.md"
    )
    assert arch_del_impact["symbols"] == ["OrderService.create_order"]

    # Entity-obfuscated dangerous link must not leak into xref.by_source as a missing file
    xref_after_del = wp.build_wiki_xref(repo)
    assert not any("&" in k for k in xref_after_del.by_source)


def test_impact_blocks_leading_hyphen_git_diff_option_injection(
    tmp_path: Path,
) -> None:
    wp = _load_wiki_portal()

    repo = tmp_path / "hyphen_guard_repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "main.py").write_text("def run() -> int:\n    return 1\n", encoding="utf-8")
    (repo / "docs" / "architecture.md").write_text(
        "# Architecture\n\n"
        "> **Code Wiki Baseline**: Verified against commit `1234abc` (Updated: `2026-12-30`).\n\n"
        "```mermaid\nflowchart LR\n  A --> B\n```\n\n"
        "- Entry: [`run`](../src/main.py#L1-L2)\n",
        encoding="utf-8",
    )

    _init_git_repo(repo)
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "c1: initial")
    (repo / "src" / "main.py").write_text("def run() -> int:\n    return 2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "c2: update main")

    pwn_base = tmp_path / "injected_diff_out"
    injected_specs = [
        f"--output={pwn_base}_single",
        f"--output={pwn_base}_range..HEAD",
        f"HEAD..--output={pwn_base}_head",
    ]
    for spec in injected_specs:
        inj_out, inj_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(inj_out), contextlib.redirect_stderr(inj_err):
            rc_inj = wp.run_impact_cli(
                ["--root", str(repo), f"--git-range={spec}", "--format", "json"]
            )
        assert rc_inj == 0
        assert "degenerate or unreachable" in inj_err.getvalue()

    leaked_files = list(tmp_path.glob("injected_diff_out*"))
    assert leaked_files == [], f"git diff option injection wrote files: {leaked_files}"


