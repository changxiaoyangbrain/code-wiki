# code-wiki

English | [简体中文](./README.zh-CN.md) | **[Live Interactive Demo Portal](https://changxiaoyangbrain.github.io/code-wiki/)**

Zero-dependency **Code Wiki** living documentation skill, 6-command unified CLI, `#L` symbol-anchor auto-sync engine, static Mermaid syntax linter, interactive HTML portal exporter, and reusable GitHub Action for AI coding agents (Antigravity, Claude Code, Codex, Cursor, Gemini CLI, Copilot CLI).

Keep your repository's architecture and core flow documents permanently synchronized with real source code across Python, TypeScript/JavaScript, Go, Rust, and Java — **without sending private code outside your machine or installing third-party runtime packages**.

---

## Core Capabilities

- **Zero Runtime Dependencies (Python 3.10+ Standard Library)** — Runs in seconds locally, via `uvx` / `pipx`, on `ubuntu-latest`, or inside air-gapped self-hosted Docker runners with zero third-party runtime packages.
- **Multi-Language Symbol-Anchor Engine (10 File Extensions)** — Indexes declaration spans across Python (`.py`), TypeScript/JavaScript (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`), Go (`.go`), Rust (`.rs`), and Java (`.java`) to verify functions, classes, methods, interfaces, structs, traits, enums, and constants still overlap `#L<start>-L<end>` anchors (supporting both implicit backtick/label detection and explicit `"symbol:Type.method"` locks).
- **One-Command `#L` Anchor & Codemap Auto-Sync (`sync`)** — Automatically recalibrates shifted Markdown `#L<start>-L<end>` spans and Codemap `.json` `locations[].lineNumber` bindings (`sync --write`) or enforces exact span alignment in CI (`sync --check`), while preserving `Code Wiki Baseline` commit SHAs so semantic drift review stays explicit.
- **Zero-Dependency Static Mermaid Syntax Linter (`mermaid-syntax`)** — Validates closed ```` ```mermaid ```` blocks and standalone `.mmd` files against common rendering failures: unquoted special characters (`()[]{}`) inside `flowchart`/`graph` node labels (e.g. flagging `A[Parse (AST)]` in favor of `A["Parse (AST)"]`), unbalanced `subgraph ... end` and `sequenceDiagram` blocks, unclosed YAML frontmatter or `%%{...}%%` directives, and invalid diagram headers.
- **Cold-Start Repository Scanner & 1-Command Initializer (`scan` & `init`)** — Maps language breakdowns, `.gitignore`-aware directories, ranked entrypoints/routes, and `#L` symbol blueprints on unfamiliar codebases, and bootstraps `.code-wiki.json` + a self-verified `docs/architecture.md` skeleton in one command.
- **Reverse Source-to-Doc Impact Analyzer (`impact`)** — Traces modified working-tree files, explicit `--files`, or PR `--git-range` diffs back to every impacted living-doc section, `#L` span, and bound symbol, with PR-ready Markdown tables for `$GITHUB_STEP_SUMMARY`.
- **Single-File Zero-XSS Interactive HTML Wiki Portal (`export`)** — Exports a self-contained 3-column HTML reader (Living Docs, Codemap Traces, Reverse Source Index, Mermaid zoom/pan, dark/light theme). Omits raw source code lines by default for enterprise confidentiality, with opt-in `--embed-source` inline code previews and `--no-cdn` / local Mermaid bundle embedding for air-gapped environments.
- **Graded Commit-Baseline `source-drift` Alerts & Safe `codewiki.google` Workflow** — Emits non-blocking GitHub Actions `::warning` annotations on routine source edits or blocks with `--fail-on-drift` during refreshes, and guides agents to consult `https://codewiki.google/github.com/<owner>/<repo>` strictly for public upstream open-source dependencies.

---

## Quick Install

### Option 1: Zero-Clone CLI Execution via `uvx` / `pipx`
Run any `code-wiki` subcommand directly without cloning, or install the console script globally:
```bash
uvx --from git+https://github.com/changxiaoyangbrain/code-wiki code-wiki verify --root .
pipx install git+https://github.com/changxiaoyangbrain/code-wiki
```

### Option 2: Universal `npx skills` CLI
```bash
npx skills add changxiaoyangbrain/code-wiki
```

### Option 3: Zero-Dependency `curl | bash` Skill Installer
Install globally for **Antigravity** (`~/.gemini/config/skills/code-wiki`) and **Codex / Gemini CLI / Cross-Agent** (`~/.agents/skills/code-wiki`):
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --global
```
*(Append `--claude` to also install into `~/.claude/skills/code-wiki`.)*

Or vendor directly into a specific project repository (`<repo>/.agents/skills/code-wiki`) so your team shares the entire zero-dependency engine via Git:
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --project path/to/your-repo
```

---

## Reusable GitHub Action & GitHub Pages Publishing

Add `.github/workflows/code-wiki.yml` to any repository — works seamlessly on both `ubuntu-latest` and self-hosted Linux containers:

```yaml
name: Code Wiki Check

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  code-wiki:
    runs-on: ubuntu-latest # or [self-hosted, linux]
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0 # full history enables commit-baseline & source-drift checks

      - uses: changxiaoyangbrain/code-wiki@v1
        with:
          fail-on-drift: "false" # emits ::warning on source drift; blocks on broken links, #L, Mermaid syntax, or symbol drift
          check-sync: "true"     # enforces exact #L & Codemap symbol span sync
          impact-range: "${{ github.event.pull_request.base.sha || github.event.before }}...${{ github.sha }}"
          export-html: "${{ runner.temp }}/code-wiki-portal.html"
```

Want to publish the interactive HTML Code Wiki portal automatically to **GitHub Pages**? Explore `code-wiki`'s own live dogfooded 3-column portal at https://changxiaoyangbrain.github.io/code-wiki/ (deployed via [.github/workflows/pages.yml](./.github/workflows/pages.yml)), or copy the ready-made least-privilege workflow template at [examples/github-pages-wiki.yml](./examples/github-pages-wiki.yml) into `.github/workflows/code-wiki-pages.yml`.

| Input | Default | Description |
| :--- | :--- | :--- |
| `root` | `"."` | Repository root directory to validate. |
| `config` | `""` | Optional path to `.code-wiki.json` (relative to `root` or absolute). |
| `paths` | `""` | Optional shell-quoted list of specific files to validate. |
| `fail-on-drift` | `"false"` | Promote `source-drift` notices to exit code `1` (`"true"` or `"false"`). |
| `skip-git-check` | `"false"` | Skip Git commit existence and `source-drift` checks (`"true"` or `"false"`). |
| `check-sync` | `"false"` | Run `code_wiki.py sync --check` and fail if explicit symbol spans or shifted anchors are out of sync (`"true"` or `"false"`). |
| `impact-range` | `""` | Optional Git revision range (`base..head` or `base...head`); runs even when `verify` fails and appends a Markdown reverse-impact report to `$GITHUB_STEP_SUMMARY`. |
| `export-html` | `""` | Optional output file path; exports the single-file HTML Code Wiki portal after `verify` (and optional `check-sync`) passes. |
| `embed-source` | `"false"` | Embed referenced `#L` source code snippets into the exported HTML portal when `export-html` is set (`"true"` or `"false"`). |

---

## Living Document, Mermaid Syntax & Multi-Language Symbol Contract

Every core Code Wiki page includes a commit-baseline blockquote beneath the `#` title, at least one closed and syntax-valid ` ```mermaid ` diagram (quoting flowchart node labels with special characters, e.g. `Parser["Parse (AST)"]`), and relative links to concrete regular files with optional multi-language `"symbol:..."` / `"symbols:..."` locks:

````markdown
# Flow 01: Multi-Language Order Pipeline

> **Code Wiki Baseline**: Verified against commit `a1b2c3d` (Updated: `2026-12-30`).

## Sequence Diagram
```mermaid
sequenceDiagram
    participant Web as TSX Checkout Page
    participant GW as Go API Gateway
    participant Py as Python Billing Service
    Web->>GW: POST /api/orders
    GW->>Py: ChargeOrder()
```

## Key Source Locations
- TSX component: [page.tsx](../../web/app/orders/[id]/page.tsx#L12-L48 "symbol:OrderDetailPage")
- Go gateway handler: [server.go](../../cmd/gateway/server.go#L35-L79 "symbol:Gateway.HandleOrder")
- Rust risk engine: [engine.rs](../../crates/risk/src/engine.rs#L24-L62 "symbol:RiskEngine::evaluate")
- Java ledger client: [LedgerClient.java](../../java/ledger/LedgerClient.java#L18-L54 "symbol:LedgerClient.recordEntry")
- Python billing service: [service.py](../../src/billing/service.py#L42-L98 "symbols:BillingService.charge,MAX_RETRY_COUNT")
````

---

## Optional Project Configuration (`.code-wiki.json`)

Out of the box, `code-wiki` auto-discovers `docs/architecture.md` (or `docs/design/architecture.md`) and `docs/flows/` (or `docs/core-business-flows/`).

To customize managed paths or ban retired internal hostnames/patterns, add `.code-wiki.json` to your repository root (or generate one automatically via `code_wiki.py init`):

```json
{
  "core_pages": [
    "docs/architecture.md",
    "docs/flows/[0-9][0-9]-*.md"
  ],
  "support_files": [
    "docs/flows/README*.md",
    "docs/flows/diagrams/*.mmd",
    "docs/flows/codemaps/*.json"
  ],
  "forbidden_patterns": [
    {
      "pattern": "legacy-api\\.example\\.internal",
      "message": "Do not reference retired internal host legacy-api.example.internal"
    }
  ]
}
```

---

## Unified CLI Usage & Self-Tests

Run the 6-command unified CLI (`code-wiki` via `uvx` / `pipx`, or `python3 skills/code-wiki/scripts/code_wiki.py`) directly on any repository:
```bash
# 1. Cold-start repository blueprint (Markdown or JSON)
python3 skills/code-wiki/scripts/code_wiki.py scan --root path/to/repo --format markdown

# 2. Bootstrap .code-wiki.json + self-verified docs/architecture.md
python3 skills/code-wiki/scripts/code_wiki.py init --root path/to/repo

# 3. Auto-calibrate shifted #L anchors and Codemap lineNumbers (preserves baseline commit SHA)
python3 skills/code-wiki/scripts/code_wiki.py sync --root path/to/repo --check
python3 skills/code-wiki/scripts/code_wiki.py sync --root path/to/repo --write

# 4. Validate links, #L anchors, multi-language symbol spans, Mermaid syntax, and baseline drift
python3 skills/code-wiki/scripts/code_wiki.py verify --root path/to/repo
python3 skills/code-wiki/scripts/code_wiki.py verify --root path/to/repo --fail-on-drift

# 5. Trace reverse source-to-doc impact for local edits or a Git revision range
python3 skills/code-wiki/scripts/code_wiki.py impact --root path/to/repo
python3 skills/code-wiki/scripts/code_wiki.py impact --root path/to/repo --git-range main...HEAD --format markdown

# 6. Export a single-file interactive HTML Code Wiki portal (add --embed-source for inline code drawer)
python3 skills/code-wiki/scripts/code_wiki.py export --root path/to/repo --output code-wiki.html
```
*(Direct invocation of `python3 skills/code-wiki/scripts/verify_code_wiki_links.py --root path/to/repo` remains 100% backward-compatible with `v0.1.0`.)*

Run the dual-mode test suite (pure stdlib auto-discovery across all `tests/test_*.py` modules, or `pytest`):
```bash
python3 tests/test_code_wiki.py
```

See [docs/architecture.md](./docs/architecture.md) for `code-wiki`'s dogfooded living architecture diagram and symbol-locked source links, and [LICENSE](./LICENSE) (MIT).
