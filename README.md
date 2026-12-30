# code-wiki

English | [简体中文](./README.zh-CN.md)

Zero-dependency **Code Wiki** living documentation skill and reusable GitHub Action for AI coding agents (Antigravity, Claude Code, Codex, Cursor, Gemini CLI, Copilot CLI).

Keep your repository's architecture and core flow documents permanently synchronized with real source code — **without sending private code outside your machine or installing third-party runtime packages**.

---

## Core Capabilities

- **Zero Runtime Dependencies (Python 3.10+ Standard Library)** — Runs in under 2 seconds locally, on `ubuntu-latest`, or inside air-gapped self-hosted Docker runners with zero `pip install` or `npm install`.
- **Dual-Mode Python `ast` Symbol-Anchor Verification** — Parses target `.py` files with stdlib `ast` to verify functions, `async def`, classes, `ClassName.method`, and `UPPER_CASE` constants still overlap `#L<start>-L<end>` anchors (supporting both implicit backtick/label detection and explicit `"symbol:Class.method"` locks).
- **Graded Commit-Baseline `source-drift` Alerts** — Tracks each core document's recorded commit SHA (`Code Wiki Baseline` or localized baseline headers). Emits non-blocking GitHub Actions `::warning` annotations on routine source edits, or blocks with `--fail-on-drift` during documentation refreshes.
- **Portable Markdown, Mermaid & Codemap Checks** — Enforces closed ` ```mermaid ` diagrams, blocks hardcoded developer home-directory paths across macOS, Linux, and Windows, rejects bare directory links, supports Next.js `[id]` and `(group)` routes, and validates Codemap `.json` traces.
- **Safe Upstream `codewiki.google` Workflow** — Guides agents to consult `https://codewiki.google/github.com/<owner>/<repo>` strictly for public open-source dependencies while protecting private repositories.

---

## Quick Install

### Option 1: Universal `npx skills` CLI
```bash
npx skills add changxiaoyangbrain/code-wiki
```

### Option 2: Zero-Dependency `curl | bash` Installer
Install globally for **Antigravity** (`~/.gemini/config/skills/code-wiki`) and **Codex / Gemini CLI / Cross-Agent** (`~/.agents/skills/code-wiki`):
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --global
```
*(Append `--claude` to also install into `~/.claude/skills/code-wiki`.)*

Or vendor directly into a specific project repository (`<repo>/.agents/skills/code-wiki`) so your team shares it via Git:
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --project path/to/your-repo
```

---

## Reusable GitHub Action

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
          fail-on-drift: "false" # emits ::warning on source drift; blocks on broken links, #L, or AST drift
```

| Input | Default | Description |
| :--- | :--- | :--- |
| `root` | `"."` | Repository root directory to validate. |
| `config` | `""` | Optional path to `.code-wiki.json` (relative to `root` or absolute). |
| `paths` | `""` | Optional shell-quoted list of specific files to validate. |
| `fail-on-drift` | `"false"` | Promote `source-drift` notices to exit code `1` (`"true"` or `"false"`). |
| `skip-git-check` | `"false"` | Skip Git commit existence and `source-drift` checks (`"true"` or `"false"`). |

---

## Living Document Contract

Every core Code Wiki page includes a commit-baseline blockquote beneath the `#` title, at least one closed ` ```mermaid ` diagram, and relative links to concrete regular files:

````markdown
# Flow 01: Order Submission

> **Code Wiki Baseline**: Verified against commit `a1b2c3d` (Updated: `2026-12-29`).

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

---

## Optional Project Configuration (`.code-wiki.json`)

Out of the box, `code-wiki` auto-discovers `docs/architecture.md` (or `docs/design/architecture.md`) and `docs/flows/` (or `docs/core-business-flows/`).

To customize managed paths or ban retired internal hostnames/patterns, add `.code-wiki.json` to your repository root:

```json
{
  "core_pages": [
    "docs/architecture.md",
    "docs/flows/[0-9][0-9]-*.md"
  ],
  "support_files": [
    "docs/flows/README.md",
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

## CLI Usage & Self-Tests

Run the bundled validator directly on any repository:
```bash
# Default graded gate (broken links / #L / AST drift -> exit 1; source-drift -> warning + exit 0)
python3 skills/code-wiki/scripts/verify_code_wiki_links.py --root path/to/repo

# Strict documentation refresh gate (source-drift -> exit 1)
python3 skills/code-wiki/scripts/verify_code_wiki_links.py --root path/to/repo --fail-on-drift
```

Run the dual-mode test suite (pure stdlib or `pytest`):
```bash
python3 tests/test_code_wiki.py
```

See [docs/architecture.md](./docs/architecture.md) for `code-wiki`'s dogfooded living architecture diagram and AST-locked source links, and [LICENSE](./LICENSE) (MIT).
