# Code Wiki Architecture

> **Code Wiki Baseline**: Verified against commit `6f1fa85` (Updated: `2026-12-29`).

This living architecture document describes `code-wiki` itself and is continuously validated in CI via `uses: ./` with `fail-on-drift: "true"`.

---

## 1. End-to-End Component Topology

```mermaid
flowchart LR
    subgraph Distribution["Install & CI Entrypoints"]
        SkillMD["Agent Skill Contract<br/>skills/code-wiki/SKILL.md"]
        Installer["Cross-Runtime Installer<br/>install.sh"]
        GHA["Composite GitHub Action<br/>action.yml"]
    end

    subgraph Engine["Zero-Dependency Validator (Python 3.10+ stdlib)"]
        ConfigLoader["Config & Discovery<br/>load_wiki_config()"]
        LinkParser["Markdown & Fence Parser<br/>_extract_markdown_link_specs()"]
        ASTEngine["Multi-Language Symbol Engine<br/>load_file_symbols()"]
        DriftEngine["Git Baseline & Drift Detector<br/>_collect_doc_source_drifts()"]
    end

    SkillMD --> Engine
    Installer --> SkillMD
    GHA --> Engine
    ConfigLoader --> LinkParser & ASTEngine & DriftEngine
```

---

## 2. Key Source Locations (AST-Locked)

- **Skill Instructions & Guardrails**: [SKILL.md](../skills/code-wiki/SKILL.md#L1-L100)
- **Configuration & Zero-Config Discovery**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L178-L352 "symbol:load_wiki_config")
- **Markdown Link & Balanced-Bracket Parser**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L417-L571 "symbol:_extract_markdown_link_specs")
- **Multi-Language Symbol Span Engine**: [symbol_indexers.py](../skills/code-wiki/scripts/symbol_indexers.py#L2248-L2283 "symbol:load_file_symbols")
- **Git Baseline & Graded `source-drift` Detector**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L710-L787 "symbol:_collect_doc_source_drifts")
- **Top-Level Orchestrator & CLI Entry**: [verify_code_wiki_links.py](../skills/code-wiki/scripts/verify_code_wiki_links.py#L1404-L1592 "symbols:verify_paths_detailed,main")
- **Composite GitHub Action**: [action.yml](../action.yml#L1-L103)
- **Cross-Runtime Installer**: [install.sh](../install.sh#L1-L148)
- **Dual-Mode Test Suite (`pytest` + stdlib `__main__`)**: [test_code_wiki.py](../tests/test_code_wiki.py#L1-L744)
