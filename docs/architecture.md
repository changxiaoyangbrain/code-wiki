# Code Wiki Architecture (v0.2.0)

> **Code Wiki Baseline**: Verified against commit `a9d7e37` (Updated: `2026-12-30`).

This living architecture document describes `code-wiki` v0.2.0 itself and is continuously dogfooded in CI via `uses: ./` with `fail-on-drift: "true"`, `impact-range`, and `export-html`.

---

## 1. End-to-End Component Topology

```mermaid
flowchart LR
    subgraph Distribution["Install, Skill & CI Entrypoints"]
        SkillMD["Agent Skill Contract (skills/code-wiki/SKILL.md)"]
        Installer["Cross-Runtime Installer (install.sh)"]
        GHA["Composite GitHub Action (action.yml)"]
    end

    CLI["Unified CLI Dispatcher (code_wiki.py: verify | scan | init | impact | export)"]

    subgraph Modules["Zero-Dependency Engine Modules (Python 3.10+ stdlib)"]
        Symbols["Module 1: Multi-Language Symbol Engine (symbol_indexers.py)"]
        Validator["Core Living-Docs Validator (verify_code_wiki_links.py)"]
        Scanner["Module 2: Repo Scanner & Initializer (repo_scanner.py)"]
        Portal["Module 3: Impact Analyzer & HTML Portal (wiki_portal.py)"]
    end

    Installer --> SkillMD
    SkillMD --> CLI
    GHA --> CLI
    CLI --> Validator & Scanner & Portal
    Validator --> Symbols
    Scanner --> Symbols & Validator
    Portal --> Symbols & Validator
```

---

## 2. Key Source Locations (Symbol-Locked)

- **Skill Instructions & Guardrails**: [SKILL.md](../skills/code-wiki/SKILL.md#L1-L133)
- **Unified 5-Subcommand CLI Dispatcher**: [code_wiki.py](../skills/code-wiki/scripts/code_wiki.py#L22-L89 "symbols:build_parser,main")
- **Multi-Language Symbol Span Engine (10 Extensions)**: [symbol_indexers.py](../skills/code-wiki/scripts/symbol_indexers.py#L2420-L2455 "symbol:load_file_symbols")
- **Configuration & Zero-Config Discovery**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L178-L352 "symbol:load_wiki_config")
- **Markdown Link & Balanced-Bracket Parser**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L417-L571 "symbol:_extract_markdown_link_specs")
- **Git Baseline & Graded `source-drift` Detector**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L710-L787 "symbol:_collect_doc_source_drifts")
- **Core Validator Orchestrator & Backward-Compatible CLI**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L1404-L1592 "symbols:verify_paths_detailed,main")
- **Cold-Start Repository Blueprint Scanner**: [repo_scanner.py](../skills/code-wiki/scripts/repo_scanner.py#L419-L561 "symbol:scan_repository")
- **Self-Verified Code Wiki Initializer & Scanner CLI**: [repo_scanner.py](../skills/code-wiki/scripts/repo_scanner.py#L806-L979 "symbols:init_code_wiki,run_scan_cli,run_init_cli")
- **Reverse Cross-Reference Graph & Impact Analyzer**: [wiki_portal.py](../skills/code-wiki/scripts/wiki_portal.py#L245-L503 "symbols:build_wiki_xref,analyze_impact")
- **Zero-XSS Single-File HTML Portal Exporter & Portal CLI**: [wiki_portal.py](../skills/code-wiki/scripts/wiki_portal.py#L2757-L3184 "symbols:export_html_portal,run_impact_cli,run_export_cli")
- **Composite GitHub Action (`verify`, `impact-range`, `export-html`)**: [action.yml](../action.yml#L1-L201)
- **Cross-Runtime Zero-Dependency Installer**: [install.sh](../install.sh#L1-L156)
- **Dual-Mode Integration & Stdlib Discovery Suite**: [test_code_wiki.py](../tests/test_code_wiki.py#L672-L1151 "symbols:test_unified_cli_installer_and_action_v02_features,run_stdlib_selftest")
