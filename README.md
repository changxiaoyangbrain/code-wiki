# code-wiki

Zero-dependency **Code Wiki** living documentation skill & GitHub Action for AI coding agents (Antigravity, Claude Code, Codex, Cursor, Gemini CLI, Copilot CLI).

Keep your repository's architecture and core flow documents permanently synchronized with real source code — **without sending private code outside your machine or installing third-party runtime packages**.

---

## ✨ Core Capabilities (核心特性)

- **Zero Runtime Dependencies (纯 Python 3.10+ 标准库)** — Runs in < 2 seconds locally, on `ubuntu-latest`, or inside air-gapped self-hosted Docker runners with zero `pip install` / `npm install`.
- **Dual-Mode Python `ast` Symbol-Anchor Verification (防函数下移静默漂移)** — Parses target `.py` files with stdlib `ast` to verify functions, `async def`, classes, `ClassName.method`, and `UPPER_CASE` constants still overlap `#L<start>-L<end>` anchors (both implicit backtick/label detection and explicit `"symbol:Class.method"` locks).
- **Graded Commit-Baseline `source-drift` Alerts (源码变更分级预警)** — Tracks each core doc's recorded commit SHA (Chinese `Code Wiki 基线` or English `Code Wiki Baseline`). Emits non-blocking GitHub Actions `::warning` annotations on routine source edits, or blocks with `--fail-on-drift` during doc refreshes.
- **Portable Markdown, Mermaid & Codemap Checks** — Enforces closed ` ```mermaid ` diagrams, blocks hardcoded developer home-directory paths (macOS, Linux, and Windows user paths), rejects bare directory links, supports Next.js `[id]` / `(group)` paths, and validates Codemap `.json` traces.
- **Safe Upstream `codewiki.google` Workflow** — Guides agents to consult `https://codewiki.google/github.com/<owner>/<repo>` strictly for public open-source dependencies while protecting private repositories.

---

## 🚀 Quick Install (一键安装技能)

### Option 1: Universal `npx skills` CLI
```bash
npx skills add changxiaoyangbrain/code-wiki
```

### Option 2: Zero-Dependency `curl | bash` Installer
Install globally for **Antigravity** (`~/.gemini/config/skills/code-wiki`) and **Codex / Gemini CLI / Cross-Agent** (`~/.agents/skills/code-wiki`):
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --global
```
*(Add `--claude` to also install into `~/.claude/skills/code-wiki`.)*

Or vendor directly into a specific project repository (`<repo>/.agents/skills/code-wiki`) so your whole team shares it via Git:
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --project /path/to/your-repo
```

---

## 🤖 Reusable GitHub Action (一行接入 PR 自动门禁)

Add `.github/workflows/code-wiki.yml` to any repository — works on both `ubuntu-latest` and self-hosted Linux containers:

```yaml
name: Code Wiki Check

on:
  pull_request:
    branches: [main]
  push:
    branches: [main]

jobs:
  code-wiki:
    runs-on: ubuntu-latest # or [self-hosted, linux]
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0 # full history enables commit-baseline & source-drift checks

      - uses: changxiaoyangbrain/code-wiki@main
        with:
          fail-on-drift: "false" # emits ::warning on source drift, blocks on broken links / #L / AST drift
```

---

## ⚙️ Optional Project Configuration (`.code-wiki.json`)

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

## 🛠️ CLI Usage & Self-Tests

Run the bundled validator directly on any repository:
```bash
# Default graded gate (broken links / #L / AST drift -> exit 1; source-drift -> warning + exit 0)
python3 skills/code-wiki/scripts/verify_code_wiki_links.py --root /path/to/repo

# Strict documentation refresh gate (source-drift -> exit 1)
python3 skills/code-wiki/scripts/verify_code_wiki_links.py --root /path/to/repo --fail-on-drift
```

Run the dual-mode test suite (pure stdlib or `pytest`):
```bash
python3 tests/test_code_wiki.py
```

See [docs/architecture.md](./docs/architecture.md) for `code-wiki`'s own dogfooded living architecture diagram and AST-locked source links, and [LICENSE](./LICENSE) (MIT).
