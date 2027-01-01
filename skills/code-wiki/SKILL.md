---
name: code-wiki
description: "Use when onboarding onto an unfamiliar codebase, bootstrapping, generating, refreshing, auto-syncing, verifying, or exporting in-repo Code Wiki living documentation (architecture overviews, core flow docs, Mermaid diagrams, Codemap JSONs, or HTML portals), when source edits cause #L line-anchor, multi-language symbol, Mermaid syntax, or commit-baseline drift, when tracing reverse source-to-doc impact, or when consulting Google Code Wiki (codewiki.google) for upstream open-source dependencies."
---
# Code Wiki Living Documentation Skill (v0.3.0)

Maintain verifiable, drift-resistant living documentation inside any Git repository with zero runtime dependencies (Python 3.10+ standard library), and safely consult public Google Code Wiki (`https://codewiki.google`) for upstream open-source dependencies.

---

## 1. Core Guardrails

1. **Private Repository Confidentiality**: Before referencing `https://codewiki.google`, distinguish private code from public open-source dependencies. Never make a private repository public or send proprietary source code, `.env` secrets, internal IPs, or domain data to external websites. Exported HTML portals omit raw source code snippets by default unless `--embed-source` is explicitly requested.
2. **In-Place Documentation Only**: Maintain architecture and flow documents in the repository's configured or existing documentation layout (configured via `.code-wiki.json`, or conventional `docs/architecture.md` / `docs/design/architecture.md` and `docs/flows/` / `docs/core-business-flows/`). Never create duplicate parallel wiki trees unless requested.
3. **Portable Relative File Links**:
   - Never write developer home-directory paths (macOS, Linux, or Windows user paths) anywhere in Markdown, `.mmd`, or `.json` files — not even inside fenced code examples.
   - Link only to **concrete regular files** using paths relative to the current `.md` file (for example `../src/app/main.py#L10-L45` or `../web/app/orders/[id]/page.tsx#L1-L30`, never bare directories).

---

## 2. Six-Command Unified CLI Lifecycle (`code_wiki.py` / `uvx`)

Locate `<SKILL_DIR>` (the directory containing this `SKILL.md`) and run commands via `python3 "<SKILL_DIR>/scripts/code_wiki.py"`, or run directly without local cloning via `uvx`:
```bash
uvx --from git+https://github.com/changxiaoyangbrain/code-wiki code-wiki verify --root "<REPO_ROOT>" --fail-on-drift
```

1. **`scan` — Cold-Start Repository Blueprint**:
   Map an unfamiliar repository's language breakdown, ranked entrypoints/routes, and real `#L` symbol spans before authoring docs:
   ```bash
   python3 "<SKILL_DIR>/scripts/code_wiki.py" scan --root "<REPO_ROOT>" --format markdown
   python3 "<SKILL_DIR>/scripts/code_wiki.py" scan --root "<REPO_ROOT>" --format json --max-files 40
   ```
2. **`init` — Bootstrap `.code-wiki.json` & `docs/architecture.md`**:
   Initialize a self-verified Code Wiki skeleton on a repository that does not yet have one (refuses to overwrite existing files unless `--force` is passed):
   ```bash
   python3 "<SKILL_DIR>/scripts/code_wiki.py" init --root "<REPO_ROOT>"
   ```
3. **`impact` — Reverse Source↔Doc Impact Analysis**:
   Trace modified working-tree files, explicit `--files`, or a `--git-range` back to every managed living doc section and `#L` anchor referencing them:
   ```bash
   python3 "<SKILL_DIR>/scripts/code_wiki.py" impact --root "<REPO_ROOT>"
   python3 "<SKILL_DIR>/scripts/code_wiki.py" impact --root "<REPO_ROOT>" --git-range <base>..<head> --format markdown
   ```
4. **`sync` — Auto-Calibrate Shifted `#L` Line Anchors & Codemap `lineNumber` Bindings**:
   Recalibrate shifted Markdown `#L<start>-L<end>` anchors and Codemap `.json` `locations[].lineNumber` entries against multi-language symbol spans (`--write` applies updates in place; `--check` exits `1` in CI if any anchor is out of sync or skipped). **Safety invariant**: `sync` never modifies `Code Wiki Baseline` / `Code Wiki 基线` commit SHAs or dates, fenced code blocks, or `.mmd` files, so semantic drift review remains explicit:
   ```bash
   # Preview anchor updates (dry-run) or enforce exact span sync in CI
   python3 "<SKILL_DIR>/scripts/code_wiki.py" sync --root "<REPO_ROOT>"
   python3 "<SKILL_DIR>/scripts/code_wiki.py" sync --root "<REPO_ROOT>" --check

   # Apply anchor calibrations in place while preserving Code Wiki Baseline SHA
   python3 "<SKILL_DIR>/scripts/code_wiki.py" sync --root "<REPO_ROOT>" --write
   ```
5. **`verify` — Zero-Dependency Living Docs & Mermaid Syntax Gate**:
   Validate relative links, `#L` bounds, multi-language symbol spans, static `mermaid-syntax` rules (on both Markdown ```` ```mermaid ```` blocks and `.mmd` files), Codemap JSON traces, banned patterns, and commit-baseline `source-drift`:
   ```bash
   # Strict refresh gate (promotes source-drift notices since baseline SHA to exit code 1)
   python3 "<SKILL_DIR>/scripts/code_wiki.py" verify --root "<REPO_ROOT>" --fail-on-drift

   # Single-file or incremental check during editing
   python3 "<SKILL_DIR>/scripts/code_wiki.py" verify --root "<REPO_ROOT>" --paths <doc_paths...>
   ```
   *(Backward-compatible direct validator invocation `python3 "<SKILL_DIR>/scripts/verify_code_wiki_links.py" --root "<REPO_ROOT>" --fail-on-drift` remains 100% supported.)*
6. **`export` — Single-File Zero-XSS Interactive HTML Portal**:
   Generate a self-contained 3-column HTML Code Wiki reader (Living Docs, Codemap Traces, Reverse Source Index, Mermaid zoom, dark/light theme):
   ```bash
   # Confidential default (zero raw source code lines embedded)
   python3 "<SKILL_DIR>/scripts/code_wiki.py" export --root "<REPO_ROOT>" --output code-wiki.html

   # Air-gapped / strict CSP mode or opt-in inline #L code preview drawer
   python3 "<SKILL_DIR>/scripts/code_wiki.py" export --root "<REPO_ROOT>" --output code-wiki.html --no-cdn
   python3 "<SKILL_DIR>/scripts/code_wiki.py" export --root "<REPO_ROOT>" --output code-wiki.html --embed-source
   ```

---

## 3. Workflow A: Generating or Refreshing In-Repo Living Docs

### Step 1: Map Scope (`scan` on New Repos, `impact` + `sync` + `git diff` on Existing Repos)
- On a cold-start repository, run `code_wiki.py scan` (or `code_wiki.py init` to scaffold `.code-wiki.json` and `docs/architecture.md`).
- When refreshing existing docs, record `git rev-parse --short HEAD`, run `code_wiki.py impact` (or `git diff <old_baseline_sha>..HEAD`), use `code_wiki.py sync --write` to auto-heal purely shifted `#L` / Codemap line numbers, and inspect every impacted section for semantic changes.

### Step 2: Read Actual Source Code (Never Infer from Stale Prose)
- Open every referenced route, service, model, schema, or UI component and verify exact line numbers, symbol names, and runtime behavior before writing links.

### Step 3: Author Using the Verifiable Core Page, Mermaid Syntax & Multi-Language Symbol Contract
Every core Code Wiki page (`docs/architecture.md`, `docs/design/architecture.md`, numbered `01-*.md` flow docs, or entries under `core_pages` in `.code-wiki.json`) MUST include:
1. A commit-baseline blockquote immediately under the `#` title (Chinese or English):
   - Chinese: `> **Code Wiki 基线**：基于提交 \`<sha>\`（更新日期：\`YYYY-MM-DD\`）核验生成。`
   - English: `> **Code Wiki Baseline**: Verified against commit \`<sha>\` (Updated: \`YYYY-MM-DD\`).`
2. At least one closed, syntax-valid ` ```mermaid ` diagram (`flowchart`, `sequenceDiagram`, `stateDiagram-v2`, `classDiagram`, `erDiagram`, etc.) passing `mermaid-syntax` static checks:
   - Always double-quote `flowchart` / `graph` node labels containing parentheses, brackets, or braces (write `Parser["Parse (AST)"]`, never `Parser[Parse (AST)]`).
   - Balance every `subgraph ... end` block and every `sequenceDiagram` `alt` / `opt` / `loop` / `par` / `critical` / `break` / `rect` / `box` ... `end` block, and close any `---` YAML frontmatter or `%%{...}%%` directive.
3. Relative file links with accurate `#L<start>-L<end>` anchors and multi-language symbol locks across all **10 supported extensions**:
   - **Python (`.py`)**: functions, `async def`, classes, `ClassName.method`, top-level `UPPER_CASE` constants.
   - **TypeScript / JavaScript (`.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, `.cjs`)**: `function`, `class`, `ClassName.method`, `interface`, `type`, `enum`, `namespace`, top-level arrow/component/constant bindings.
   - **Go (`.go`)**: `func`, value/pointer receiver methods (`RecvType.Method`), `type` (`struct`/`interface`), top-level `const` / `var`.
   - **Rust (`.rs`)**: `fn`, `struct`, `enum`, `trait`, `union`, `type`, `mod`, `const`, `static`, and `impl` items (`TypeName.method` or `TypeName::method`).
   - **Java (`.java`)**: `class`, `interface`, `enum`, `@interface`, `record`, constructors, `ClassName.method`, nested types, `static final` constants.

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
- TSX page component: [page.tsx](../../web/app/orders/[id]/page.tsx#L12-L48 "symbol:OrderDetailPage")
- Go gateway handler: [server.go](../../cmd/gateway/server.go#L35-L79 "symbol:Gateway.HandleOrder")
- Rust risk engine: [engine.rs](../../crates/risk/src/engine.rs#L24-L62 "symbol:RiskEngine::evaluate")
- Java ledger adapter: [LedgerClient.java](../../java/ledger/LedgerClient.java#L18-L54 "symbol:LedgerClient.recordEntry")
- Python billing service: [service.py](../../src/billing/service.py#L42-L98 "symbols:BillingService.charge,MAX_RETRY_COUNT")
````

- **Dual-Mode Symbol Locking**:
  - *Implicit*: `[label]` identifiers or backticked symbols in the same bullet/table cell are automatically checked against the target file's symbol spans (`ast-symbol-drift`).
  - *Explicit*: Add `"symbol:Type.method"` (or comma-separated `"symbols:Type.run,MAX_RETRIES"`) as the Markdown link title, or `"symbol": "Type.method"` on a Codemap JSON `locations[]` entry.
- **Custom Repository Layout (`.code-wiki.json`)**:
  ```json
  {
    "core_pages": ["docs/architecture.md", "docs/flows/[0-9][0-9]-*.md"],
    "support_files": ["docs/flows/README*.md", "docs/flows/diagrams/*.mmd", "docs/flows/codemaps/*.json"],
    "forbidden_patterns": [
      {"pattern": "legacy-api\\.internal", "message": "Do not reference retired host legacy-api.internal"}
    ]
  }
  ```

### Step 4: Verify Zero Violations, Exact Sync & Zero Drift Before Claiming Completion
Run `python3 "<SKILL_DIR>/scripts/code_wiki.py" verify --root "<REPO_ROOT>" --fail-on-drift` and `python3 "<SKILL_DIR>/scripts/code_wiki.py" sync --root "<REPO_ROOT>" --check` (plus any repo-specific docs check script). Note: when committing both source changes and living docs in the same branch, commit source changes first so you can stamp that exact code commit SHA into the `Code Wiki Baseline` header of your docs commit — guaranteeing `0 violations`, `0 updates`, and `0` `source-drift` notices.

---

## 4. Workflow B: Consulting Public Google Code Wiki for Upstream Dependencies

When investigating third-party open-source frameworks or libraries:
- **Canonical URL Pattern**: `https://codewiki.google/github.com/<owner>/<repo>` (for example `https://codewiki.google/github.com/fastapi/fastapi`, `https://codewiki.google/github.com/vercel/next.js`, `https://codewiki.google/github.com/sqlalchemy/sqlalchemy`).
- **SPA Rendering Note**: `codewiki.google` is a client-rendered Angular SPA; plain `curl` only returns the HTML shell (`HTTP 200`). Open it in a real browser or query via an optional local read-only MCP client (`npx -y codewiki-mcp@latest`) strictly for **public** upstream repositories.
