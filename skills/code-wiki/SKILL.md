---
name: code-wiki
description: "Use when generating, refreshing, or verifying in-repo Code Wiki living documentation (architecture overviews, core flow docs, Mermaid diagrams, or Codemap JSONs), when source changes cause #L line-anchor, Python symbol, or commit-baseline drift, or when consulting Google Code Wiki (codewiki.google) for upstream open-source dependencies."
---
# Code Wiki Living Documentation Skill

Maintain verifiable, drift-resistant living documentation inside any Git repository, and safely consult public Google Code Wiki (`https://codewiki.google`) for upstream open-source dependencies.

---

## 1. Core Guardrails

1. **Private Repository Confidentiality**: Before referencing `https://codewiki.google`, distinguish private code from public open-source dependencies. Never make a private repository public or send proprietary source code, `.env` secrets, internal IPs, or domain data to external websites.
2. **In-Place Documentation Only**: Maintain architecture and flow documents in the repository's configured or existing documentation layout (configured via `.code-wiki.json`, or conventional `docs/architecture.md` / `docs/design/architecture.md` and `docs/flows/` / `docs/core-business-flows/`). Never create duplicate parallel wiki trees unless requested.
3. **Portable Relative File Links**:
   - Never write developer-machine paths (`/Users/...`, `/Volumes/...`, `/home/<user>/...`, `C:\Users\...`) in Markdown, `.mmd`, or `.json` files — not even inside fenced examples.
   - Link only to **concrete regular files** using paths relative to the current `.md` file (for example `../src/app/main.py#L10-L45` or `../web/app/orders/[id]/page.tsx#L1-L30`, never bare directories).

---

## 2. Workflow A: Generating or Refreshing In-Repo Living Docs

Follow these 4 steps whenever creating or syncing architecture/flow documentation:

### Step 1: Pin Commit Baseline & Scan Drift Scope
- Record the current short commit SHA:
  ```bash
  git rev-parse --short HEAD
  ```
- When refreshing an existing doc with a recorded baseline SHA, inspect real code diffs since that SHA and grep across all managed docs for cross-references to the modified files:
  ```bash
  git diff <old_baseline_sha>..HEAD -- <source_dirs>
  rg -n "<changed_filename>" docs/
  ```

### Step 2: Read Actual Source Code (Never Infer from Stale Prose)
- Open every referenced route, service, model, schema, or frontend component and verify exact line numbers, symbol names, and runtime defaults before writing links.

### Step 3: Author Using the Verifiable Core Page Contract
Every core Code Wiki page (`docs/architecture.md`, `docs/design/architecture.md`, numbered `01-*.md` flow docs, or entries under `core_pages` in `.code-wiki.json`) MUST include:
1. A commit-baseline blockquote immediately under the `#` title (Chinese or English):
   - Chinese: `> **Code Wiki 基线**：基于提交 \`<sha>\`（更新日期：\`YYYY-MM-DD\`）核验生成。`
   - English: `> **Code Wiki Baseline**: Verified against commit \`<sha>\` (Updated: \`YYYY-MM-DD\`).`
2. At least one closed ` ```mermaid ` diagram (`flowchart`, `sequenceDiagram`, `stateDiagram-v2`, `classDiagram`, or `erDiagram`).
3. Relative file links with accurate `#L<start>-L<end>` anchors.

````markdown
# Flow 01: Order Submission

> **Code Wiki 基线**：基于提交 `a1b2c3d`（更新日期：`2026-12-29`）核验生成。

## Sequence Diagram
```mermaid
sequenceDiagram
    participant Web as Frontend
    participant API as Backend Service
    Web->>API: POST /api/orders
```

## Key Source Locations
- Route handler: [routes.py](../../src/orders/routes.py#L18-L64)
- Explicit Python AST symbol lock: [service.py](../../src/orders/service.py#L42-L98 "symbol:OrderService.create_order")
````

- **Python `ast` Dual-Mode Symbol Locking**:
  - *Implicit*: `[label]` identifiers or backticked Python functions, `ClassName.method`, classes, and `UPPER_CASE` constants in the same bullet/table cell are automatically checked against the target `.py` AST definition spans (`ast-symbol-drift`).
  - *Explicit*: Add `"symbol:ClassName.method"` (or comma-separated `"symbols:ClassA.run,MAX_RETRIES"`) as the Markdown link title, or `"symbol": "ClassName.method"` on a Codemap JSON `locations[]` item, to strictly lock `#L` / `lineNumber` to that symbol's AST span.
- **Custom Repository Layout (`.code-wiki.json`)**:
  If a project uses non-standard doc folders or project-specific banned regexes, configure `.code-wiki.json` at the repo root:
  ```json
  {
    "core_pages": ["docs/architecture.md", "docs/flows/[0-9][0-9]-*.md"],
    "support_files": ["docs/flows/README.md", "docs/flows/diagrams/*.mmd", "docs/flows/codemaps/*.json"],
    "forbidden_patterns": [
      {"pattern": "legacy-api\\.internal", "message": "Do not reference retired host legacy-api.internal"}
    ]
  }
  ```

### Step 4: Run the Bundled Zero-Dependency Validator Gate
Locate `<SKILL_DIR>` (the directory containing this `SKILL.md`) and run the bundled validator through `python3`:

```bash
# Strict refresh gate (promotes source-drift warnings since baseline SHA to exit code 1)
python3 "<SKILL_DIR>/scripts/verify_code_wiki_links.py" --root "<REPO_ROOT>" --fail-on-drift

# Single-file or incremental check during editing
python3 "<SKILL_DIR>/scripts/verify_code_wiki_links.py" --root "<REPO_ROOT>" --paths <doc_paths...>
```
*(If the target repository also maintains its own repo-specific wrapper or docs placement check such as `scripts/check-docs.sh`, run that before committing.)*

Only claim completion after `--fail-on-drift` exits with code `0` (`0 violations`).

---

## 3. Workflow B: Consulting Public Google Code Wiki for Upstream Dependencies

When investigating third-party open-source frameworks or libraries:
- **Canonical URL Pattern**: `https://codewiki.google/github.com/<owner>/<repo>` (for example `https://codewiki.google/github.com/fastapi/fastapi`, `https://codewiki.google/github.com/vercel/next.js`, `https://codewiki.google/github.com/sqlalchemy/sqlalchemy`).
- **SPA Rendering Note**: `codewiki.google` is a client-rendered Angular SPA; plain `curl` only returns the HTML shell (`HTTP 200`). Open it in a real browser or query via an optional local read-only MCP client (`npx -y codewiki-mcp@latest`) strictly for **public** upstream repositories.
