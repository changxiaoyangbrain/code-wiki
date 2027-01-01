# code-wiki

[English](./README.md) | 简体中文 | **[在线交互演示站 (GitHub Pages)](https://changxiaoyangbrain.github.io/code-wiki/)**

零依赖 **Code Wiki** 活文档技能包、6 大子命令统一 CLI、`#L` 符号锚点自动同步引擎、Mermaid 静态语法排雷器、单文件交互式 HTML 门户导出器与可复用 GitHub Action，面向主流 AI 编程助手（Antigravity、Claude Code、Codex、Cursor、Gemini CLI、Copilot CLI）。

让仓库内的架构总览与核心业务流程文档跨 Python、TypeScript/JavaScript、Go、Rust 与 Java 始终与真实源码保持同步——**无需外发任何私有代码，也无需安装任何第三方运行时依赖包**。

---

## 核心特性

- **零运行时依赖（纯 Python 3.10+ 标准库）** — 本地、`uvx` / `pipx` 免克隆调用、`ubuntu-latest` 或离线内网自托管 Docker 容器中均可秒级跑完 6 大子命令，零第三方运行时依赖。
- **多语言零依赖符号锚点引擎（覆盖 5 大语言生态 / 10 种扩展名）** — 原生解析 Python（`.py`）、TypeScript/JavaScript（`.ts`、`.tsx`、`.js`、`.jsx`、`.mjs`、`.cjs`）、Go（`.go`）、Rust（`.rs`）与 Java（`.java`）的函数、类、方法、接口、结构体、Trait、枚举与常量定义区间，防止代码增删导致 `#L<起始>-L<结束>` 锚点静默漂移（同时支持隐式标签/反引号核对与 `"symbol:Type.method"` 显式强锁）。
- **一键自动校准漂移行号锚点与 Codemap（`sync`）** — 代码增删导致函数行号平移时，一条 `sync --write` 命令即可跨 10 种语言自动校准 Markdown `#L<起始>-L<结束>` 区间与 Codemap `.json` 中的 `locations[].lineNumber`（CI 中可通过 `sync --check` 强制校验区间精确对齐），且严格保持 `Code Wiki 基线` 提交 SHA 不变以保障语义人工复核。
- **零依赖 Mermaid 静态语法与节点排雷（`mermaid-syntax`）** — 对 Markdown 中的闭合 ```` ```mermaid ```` 代码块与独立 `.mmd` 文件执行静态语法检查，精准拦截流程图节点未加双引号的括号/花括号字符（例如提示将 `A[解析 (AST)]` 修正为 `A["解析 (AST)"]`）、未闭合的 `subgraph ... end` 与 `sequenceDiagram` 结构块、未闭合的 YAML Frontmatter / `%%{...}%%` 指令以及非法图表头部。
- **冷启动仓库扫描与一键自举初始化（`scan` & `init`）** — 自动遵循 `.gitignore` 盘点陌生仓库的语言分布、顶层目录、高优先级入口/路由以及真实 `#L` 符号蓝图；一条 `init` 命令即可生成 `.code-wiki.json` 与自校验零违规的 `docs/architecture.md` 骨架。
- **源码→活文档反向影响面分析（`impact`）** — 将本地未提交改动、`--files` 指定文件或 PR `--git-range` 变更精确反查至受影响的活文档章节、行号与 `#L` 符号锚点，并支持输出可直接写入 `$GITHUB_STEP_SUMMARY` 的 Markdown 汇总表。
- **零 XSS 单文件交互式 HTML Wiki 门户（`export`）** — 导出一份独立离线可用的三栏交互式 HTML 阅读器（活文档阅读、Codemap 调用链、源码反向索引、Mermaid 缩放与源码切换、亮/暗主题）。默认不内嵌源码正文以保障企业级机密安全，支持通过 `--embed-source` 按需开启行内代码抽屉，并支持 `--no-cdn` 或内联本地 Mermaid 脚本实现纯离线渲染。
- **提交基线 `source-drift` 分级预警与安全联动 `codewiki.google`** — 常规代码修改输出 GitHub Actions `::warning` 黄灯提示而不阻塞合并，文档收口时通过 `--fail-on-drift` 升级为红灯强门禁；同时规范 AI 助手仅对公开上游开源依赖访问 `https://codewiki.google/github.com/<owner>/<repo>`。

---

## 快速安装

### 方式一：通过 `uvx` / `pipx` 免克隆直接运行 CLI
无需手动克隆仓库即可直接执行任意子命令，或全局安装 `code-wiki` 命令：
```bash
uvx --from git+https://github.com/changxiaoyangbrain/code-wiki code-wiki verify --root .
pipx install git+https://github.com/changxiaoyangbrain/code-wiki
```

### 方式二：通过通用 `npx skills` CLI 安装技能
```bash
npx skills add changxiaoyangbrain/code-wiki
```

### 方式三：通过零依赖 `curl | bash` 脚本一键安装技能
安装到本机全局技能目录，同时覆盖 **Antigravity**（`~/.gemini/config/skills/code-wiki`）与 **Codex / Gemini CLI / 跨工具通用目录**（`~/.agents/skills/code-wiki`）：
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --global
```
*（追加 `--claude` 可同时安装至 `~/.claude/skills/code-wiki`。）*

或者直接安装到指定项目仓库（`<repo>/.agents/skills/code-wiki`），将整套零依赖校验与同步脚本随 Git 提交共享给团队成员：
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --project path/to/your-repo
```

---

## 可复用 GitHub Action 与 GitHub Pages 自动发布

在任意仓库中新建 `.github/workflows/code-wiki.yml`，同时支持 GitHub 官方 `ubuntu-latest` 与内网自托管 Linux 容器 Runner：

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
    runs-on: ubuntu-latest # 或 [self-hosted, linux]
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0 # 拉取完整历史以启用基线提交校验与 source-drift 源码变更检测

      - uses: changxiaoyangbrain/code-wiki@v1
        with:
          fail-on-drift: "false" # 源码变更默认发 ::warning 提示；死链、#L 越界、Mermaid 语法错误或符号漂移则红灯拦截
          check-sync: "true"     # 校验显式符号区间与 #L / Codemap 行号是否保持精确同步
          impact-range: "${{ github.event.pull_request.base.sha || github.event.before }}...${{ github.sha }}"
          export-html: "${{ runner.temp }}/code-wiki-portal.html"
```

如需将交互式 HTML Code Wiki 门户自动部署到 **GitHub Pages**，可先在线体验本仓库实时构建的自举三栏交互门户 https://changxiaoyangbrain.github.io/code-wiki/（由 [.github/workflows/pages.yml](./.github/workflows/pages.yml) 自动发布），或直接复制最小权限工作流模板 [examples/github-pages-wiki.yml](./examples/github-pages-wiki.yml) 到目标仓库的 `.github/workflows/code-wiki-pages.yml`。

| 输入参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `root` | `"."` | 待校验的目标仓库根目录。 |
| `config` | `""` | 可选 `.code-wiki.json` 配置文件路径（相对 `root` 或绝对路径）。 |
| `paths` | `""` | 可选显式待校验文件列表（支持引号包裹含空格路径）。 |
| `fail-on-drift` | `"false"` | 是否将 `source-drift` 源码漂移提示升级为退出码 `1`（`"true"` 或 `"false"`）。 |
| `skip-git-check` | `"false"` | 是否跳过 Git 基线提交存在性与源码漂移检查（`"true"` 或 `"false"`）。 |
| `check-sync` | `"false"` | 是否运行 `code_wiki.py sync --check` 并在锚点未精确同步时返回非零退出码（`"true"` 或 `"false"`）。 |
| `impact-range` | `""` | 可选 Git 变更区间（如 `base..head` 或 `base...head`）；即使 `verify` 失败也会执行并将反向影响 Markdown 报表追加至 `$GITHUB_STEP_SUMMARY`。 |
| `export-html` | `""` | 可选 HTML 导出路径；仅当 `verify`（及可选 `check-sync`）通过后生成单文件交互式 Code Wiki 门户。 |
| `embed-source` | `"false"` | 启用 `export-html` 时是否内嵌被引用 `#L` 区间的源码片段（`"true"` 或 `"false"`，默认不内嵌源码）。 |

---

## 活文档编写、Mermaid 语法与多语言符号锚点规范

每篇核心活文档需在一级标题下方声明基准提交 SHA，包含至少一个闭合且通过静态排雷的 ` ```mermaid ` 图表（流程图节点标签含括号等特殊字符时务必使用双引号，如 `Parser["解析 (AST)"]`），并使用指向具体普通文件的相对路径链接与多语言 `"symbol:..."` / `"symbols:..."` 符号强锁：

````markdown
# 流程 01：跨语言订单创建与结算链路

> **Code Wiki 基线**：基于提交 `a1b2c3d`（更新日期：`2026-12-30`）核验生成。

## 端到端时序图
```mermaid
sequenceDiagram
    participant Web as TSX 结算页面
    participant GW as Go API 网关
    participant Py as Python 计费服务
    Web->>GW: POST /api/orders
    GW->>Py: ChargeOrder()
```

## 关键源码定位
- TSX 页面组件：[page.tsx](../../web/app/orders/[id]/page.tsx#L12-L48 "symbol:OrderDetailPage")
- Go 网关处理器：[server.go](../../cmd/gateway/server.go#L35-L79 "symbol:Gateway.HandleOrder")
- Rust 风控引擎：[engine.rs](../../crates/risk/src/engine.rs#L24-L62 "symbol:RiskEngine::evaluate")
- Java 账本客户端：[LedgerClient.java](../../java/ledger/LedgerClient.java#L18-L54 "symbol:LedgerClient.recordEntry")
- Python 计费服务：[service.py](../../src/billing/service.py#L42-L98 "symbols:BillingService.charge,MAX_RETRY_COUNT")
````

---

## 可选项目配置（`.code-wiki.json`）

开箱默认情况下，`code-wiki` 会自动发现仓库中的 `docs/architecture.md`（或 `docs/design/architecture.md`）以及 `docs/flows/`（或 `docs/core-business-flows/`）。

若项目采用自定义文档目录，或希望拦截已下线的旧域名/旧配置写法，可在仓库根目录放置 `.code-wiki.json`（或通过 `code_wiki.py init` 自动生成）：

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
      "message": "禁止引用已下线的旧内网域名 legacy-api.example.internal"
    }
  ]
}
```

---

## 统一命令行用法与自测

直接在任意仓库上运行 6 大子命令统一 CLI（通过 `uvx` / `pipx` 调用 `code-wiki`，或运行 `python3 skills/code-wiki/scripts/code_wiki.py`）：
```bash
# 1. 冷启动扫描仓库语言分布、核心入口与 #L 符号蓝图（支持 markdown / json）
python3 skills/code-wiki/scripts/code_wiki.py scan --root path/to/repo --format markdown

# 2. 一键初始化 .code-wiki.json 与自校验通过的 docs/architecture.md 骨架
python3 skills/code-wiki/scripts/code_wiki.py init --root path/to/repo

# 3. 自动校准平移的 #L 行号锚点与 Codemap lineNumber（严格保留基线提交 SHA）
python3 skills/code-wiki/scripts/code_wiki.py sync --root path/to/repo --check
python3 skills/code-wiki/scripts/code_wiki.py sync --root path/to/repo --write

# 4. 校验死链、#L 行号、多语言符号区间、Mermaid 静态语法、Codemap 与提交基线漂移
python3 skills/code-wiki/scripts/code_wiki.py verify --root path/to/repo
python3 skills/code-wiki/scripts/code_wiki.py verify --root path/to/repo --fail-on-drift

# 5. 反查本地改动或指定 Git 区间影响的活文档章节
python3 skills/code-wiki/scripts/code_wiki.py impact --root path/to/repo
python3 skills/code-wiki/scripts/code_wiki.py impact --root path/to/repo --git-range main...HEAD --format markdown

# 6. 导出零 XSS 单文件交互式 HTML 门户（默认不嵌源码，加 --embed-source 开启代码预览抽屉）
python3 skills/code-wiki/scripts/code_wiki.py export --root path/to/repo --output code-wiki.html
```
*（直接调用 `python3 skills/code-wiki/scripts/verify_code_wiki_links.py --root path/to/repo` 仍保持与 `v0.1.0` 100% 向后兼容。）*

运行双模式测试套件（纯标准库自动发现运行全部 `tests/test_*.py` 或使用 `pytest`）：
```bash
python3 tests/test_code_wiki.py
```

本仓库自身的自举架构图与多模块符号强锁源码索引请参见 [docs/architecture.md](./docs/architecture.md)，开源许可证参见 [LICENSE](./LICENSE)（MIT）。
