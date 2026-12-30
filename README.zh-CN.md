# code-wiki

[English](./README.md) | 简体中文

零依赖 **Code Wiki** 活文档技能包与可复用 GitHub Action，面向主流 AI 编程助手（Antigravity、Claude Code、Codex、Cursor、Gemini CLI、Copilot CLI）。

让仓库内的架构总览与核心业务流程文档始终与真实源码保持同步——**无需外发任何私有代码，也无需安装任何第三方运行时依赖包**。

---

## 核心特性

- **零运行时依赖（纯 Python 3.10+ 标准库）** — 本地、`ubuntu-latest` 或离线内网自托管 Docker 容器中均可在 2 秒内跑完，零 `pip install`、零 `npm install` 开销。
- **Python `ast` 双模符号锚点核对（防函数下移静默漂移）** — 使用标准库 `ast` 解析目标 `.py` 文件，校验函数、`async def`、类、`ClassName.method` 及全大写模块常量的真实定义区间是否仍与 `#L<起始>-L<结束>` 锚点重合（同时支持链接标签/反引号隐式自动核对与 `"symbol:Class.method"` 显式强锁）。
- **提交基线 `source-drift` 分级预警** — 追踪每篇核心活文档顶部的基准提交 SHA（同时支持中文 `Code Wiki 基线` 与英文 `Code Wiki Baseline` 标头）：常规业务代码小修时输出 GitHub Actions `::warning` 黄灯注解且不阻塞合并；执行文档刷新收口时可通过 `--fail-on-drift` 升级为红灯强校验。
- **跨平台链接、Mermaid 图与 Codemap 守卫** — 强制核心页面包含闭合的 ` ```mermaid ` 图表，拦截 macOS / Linux / Windows 开发机用户目录硬编码路径，拒绝裸目录链接，兼容 Next.js `[id]` 动态路由与 `(group)` 路由组括号，并校验 Codemap `.json` 调用链坐标。
- **安全联动公开版 `codewiki.google`** — 规范 AI 助手仅针对公开上游开源依赖查阅 `https://codewiki.google/github.com/<owner>/<repo>`，严防私有仓库代码或内部配置外泄。

---

## 快速安装

### 方式一：通过通用 `npx skills` CLI 安装
```bash
npx skills add changxiaoyangbrain/code-wiki
```

### 方式二：通过零依赖 `curl | bash` 脚本一键安装
安装到本机全局技能目录，同时覆盖 **Antigravity**（`~/.gemini/config/skills/code-wiki`）与 **Codex / Gemini CLI / 跨工具通用目录**（`~/.agents/skills/code-wiki`）：
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --global
```
*（追加 `--claude` 可同时安装至 `~/.claude/skills/code-wiki`。）*

或者直接安装到指定项目仓库（`<repo>/.agents/skills/code-wiki`），随 Git 提交共享给团队所有成员：
```bash
curl -fsSL https://raw.githubusercontent.com/changxiaoyangbrain/code-wiki/main/install.sh | bash -s -- --project path/to/your-repo
```

---

## 可复用 GitHub Action（一行接入 PR 自动门禁）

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
          fail-on-drift: "false" # 源码变更默认发 ::warning 提示；死链、#L 越界或 AST 符号漂移则红灯拦截
```

| 输入参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `root` | `"."` | 待校验的目标仓库根目录。 |
| `config` | `""` | 可选 `.code-wiki.json` 配置文件路径（相对 `root` 或绝对路径）。 |
| `paths` | `""` | 可选显式待校验文件列表（支持引号包裹含空格路径）。 |
| `fail-on-drift` | `"false"` | 是否将 `source-drift` 源码漂移提示升级为退出码 `1`（`"true"` 或 `"false"`）。 |
| `skip-git-check` | `"false"` | 是否跳过 Git 基线提交存在性与源码漂移检查（`"true"` 或 `"false"`）。 |

---

## 活文档编写规范

每篇核心活文档需在一级标题下方声明基准提交 SHA，包含至少一个闭合的 ` ```mermaid ` 图表，并使用指向具体普通文件的相对路径链接：

````markdown
# 流程 01：订单创建与提交流程

> **Code Wiki 基线**：基于提交 `a1b2c3d`（更新日期：`2026-12-29`）核验生成。

## 端到端时序图
```mermaid
sequenceDiagram
    participant Web as 前端页面
    participant API as 后端服务
    Web->>API: POST /api/orders
```

## 关键源码定位
- 路由入口：[routes.py](../../src/orders/routes.py#L18-L64)
- Python AST 显式符号强锁：[service.py](../../src/orders/service.py#L42-L98 "symbol:OrderService.create_order")
````

---

## 可选项目配置（`.code-wiki.json`）

开箱默认情况下，`code-wiki` 会自动发现仓库中的 `docs/architecture.md`（或 `docs/design/architecture.md`）以及 `docs/flows/`（或 `docs/core-business-flows/`）。

若项目采用自定义文档目录，或希望拦截已下线的旧域名/旧配置写法，可在仓库根目录放置 `.code-wiki.json`：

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
      "message": "禁止引用已下线的旧内网域名 legacy-api.example.internal"
    }
  ]
}
```

---

## 命令行用法与自测

直接在任意仓库上运行内置校验脚本：
```bash
# 日常分级门禁模式（死链 / #L 越界 / AST 符号偏移 -> 退出码 1；关联源码变更 -> 黄灯提示 + 退出码 0）
python3 skills/code-wiki/scripts/verify_code_wiki_links.py --root path/to/repo

# 活文档刷新收口严格模式（关联源码变更同样升级为退出码 1，要求 0 违规 + 0 漂移）
python3 skills/code-wiki/scripts/verify_code_wiki_links.py --root path/to/repo --fail-on-drift
```

运行双模式测试套件（纯标准库直跑或 `pytest`）：
```bash
python3 tests/test_code_wiki.py
```

本仓库自身的自举架构图与 AST 强锁源码索引请参见 [docs/architecture.md](./docs/architecture.md)，开源许可证参见 [LICENSE](./LICENSE)（MIT）。
