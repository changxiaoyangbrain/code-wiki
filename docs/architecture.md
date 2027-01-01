# Code Wiki Architecture (v0.3.0)

> **Code Wiki Baseline**: Verified against commit `951bcd1` (Updated: `2027-01-01`).

This living architecture document describes `code-wiki` v0.3.0 itself, is continuously dogfooded in CI via `uses: ./` (`fail-on-drift: "true"`, `check-sync: "true"`, `impact-range`, `export-html`), and powers the live interactive GitHub Pages demo portal at https://changxiaoyangbrain.github.io/code-wiki/.

---

## 1. End-to-End Component Topology

```mermaid
flowchart LR
    subgraph Distribution["Install, Packaging, Skill & CI Entrypoints"]
        SkillMD["Agent Skill Contract (skills/code-wiki/SKILL.md)"]
        Installer["Cross-Runtime Installer (install.sh)"]
        PyProject["Zero-Duplication Packaging (pyproject.toml)"]
        GHA["Composite GitHub Action (action.yml)"]
        PagesWF["Pages Workflow & Template (.github/workflows/pages.yml)"]
    end

    CLI["Unified CLI Dispatcher (code_wiki.py: verify | scan | init | sync | impact | export)"]

    subgraph Modules["Zero-Dependency Engine Modules (Python 3.10+ stdlib)"]
        Symbols["Module 1: Multi-Language Symbol Engine (symbol_indexers.py)"]
        MermaidLint["Module 2: Static Mermaid Syntax Linter (mermaid_linter.py)"]
        Validator["Core Living-Docs Validator (verify_code_wiki_links.py)"]
        Syncer["Module 3: Anchor & Codemap Auto-Sync (anchor_sync.py)"]
        Scanner["Module 4: Repo Scanner & Initializer (repo_scanner.py)"]
        Portal["Module 5: Impact Analyzer & HTML Portal (wiki_portal.py)"]
    end

    Installer --> SkillMD
    SkillMD --> CLI
    PyProject --> CLI
    PagesWF --> GHA
    GHA --> CLI
    CLI --> Validator & Syncer & Scanner & Portal
    Validator --> Symbols & MermaidLint
    Syncer --> Symbols & Validator
    Scanner --> Symbols & Validator
    Portal --> Symbols & Validator
```

---

## 2. Key Source Locations (Symbol-Locked)

- **Skill Instructions & Guardrails**: [SKILL.md](../skills/code-wiki/SKILL.md#L1-L148)
- **Zero-Duplication `uvx` / `pipx` / `pip` Package Manifest**: [pyproject.toml](../pyproject.toml#L1-L47)
- **Unified 6-Subcommand CLI Dispatcher**: [code_wiki.py](../skills/code-wiki/scripts/code_wiki.py#L23-L97 "symbols:build_parser,main")
- **Multi-Language Symbol Span Engine (10 Extensions)**: [symbol_indexers.py](../skills/code-wiki/scripts/symbol_indexers.py#L2710-L2745 "symbol:load_file_symbols")
- **Static Mermaid Syntax & Node-Label Linter**: [mermaid_linter.py](../skills/code-wiki/scripts/mermaid_linter.py#L1010-L1080 "symbol:lint_mermaid_lines")
- **Multi-Language `#L` Anchor & Codemap Auto-Sync Engine**: [anchor_sync.py](../skills/code-wiki/scripts/anchor_sync.py#L941-L1190 "symbols:sync_anchors,run_sync_cli")
- **Configuration & Zero-Config Discovery**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L180-L354 "symbol:load_wiki_config")
- **Markdown Link & Balanced-Bracket Parser**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L419-L573 "symbol:_extract_markdown_link_specs")
- **Git Baseline & Graded `source-drift` Detector**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L712-L789 "symbol:_collect_doc_source_drifts")
- **Core Validator Orchestrator & Backward-Compatible CLI**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L1427-L1615 "symbols:verify_paths_detailed,main")
- **Cold-Start Repository Blueprint Scanner**: [repo_scanner.py](../skills/code-wiki/scripts/repo_scanner.py#L419-L568 "symbol:scan_repository")
- **Self-Verified Code Wiki Initializer & Scanner CLI**: [repo_scanner.py](../skills/code-wiki/scripts/repo_scanner.py#L818-L993 "symbols:init_code_wiki,run_scan_cli,run_init_cli")
- **Reverse Cross-Reference Graph & Impact Analyzer**: [wiki_portal.py](../skills/code-wiki/scripts/wiki_portal.py#L245-L515 "symbols:build_wiki_xref,analyze_impact")
- **Zero-XSS Single-File HTML Portal Exporter & Portal CLI**: [wiki_portal.py](../skills/code-wiki/scripts/wiki_portal.py#L2783-L3210 "symbols:export_html_portal,run_impact_cli,run_export_cli")
- **Dogfooded CLI & Portal Execution Codemap**: [cli-execution-pipeline.json](./codemaps/cli-execution-pipeline.json)
- **Composite GitHub Action (`verify`, `check-sync`, `impact-range`, `export-html`)**: [action.yml](../action.yml#L1-L227)
- **Live GitHub Pages Dogfooding Workflow**: [pages.yml](../.github/workflows/pages.yml#L1-L56)
- **GitHub Pages Portal Publishing Workflow Template**: [github-pages-wiki.yml](../examples/github-pages-wiki.yml#L1-L66)
- **Cross-Runtime Zero-Dependency Installer**: [install.sh](../install.sh#L1-L156)
- **Dual-Mode Integration & Stdlib Discovery Suite**: [test_code_wiki.py](../tests/test_code_wiki.py#L672-L1545 "symbols:test_unified_cli_installer_and_action_v02_features,test_v03_sync_mermaid_packaging_and_pages_template,run_stdlib_selftest")
