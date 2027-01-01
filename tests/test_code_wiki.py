#!/usr/bin/env python3
"""Dual-mode (pytest + pure-stdlib __main__) test suite for universal code-wiki."""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import json
import os
import subprocess
import sys
import tempfile
import traceback
from pathlib import Path
from urllib.parse import quote

REPO_ROOT = Path(__file__).resolve().parents[1]
VALIDATOR_PATH = (
    REPO_ROOT / "skills" / "code-wiki" / "scripts" / "verify_code_wiki_links.py"
)


def _load_module():
    assert VALIDATOR_PATH.is_file(), f"Missing validator script: {VALIDATOR_PATH}"
    spec = importlib.util.spec_from_file_location("verify_code_wiki_links", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _seed_default_repo(root: Path, *, english_header: bool = False) -> None:
    (root / "docs" / "flows" / "diagrams").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "flows" / "codemaps").mkdir(parents=True, exist_ok=True)
    (root / "src" / "orders").mkdir(parents=True, exist_ok=True)
    (root / "web" / "app" / "items" / "[id]").mkdir(parents=True, exist_ok=True)

    (root / "src" / "orders" / "service.py").write_text(
        "MAX_ORDER_ITEMS = 50\n\n\nclass OrderService:\n    def create_order(self) -> bool:\n        return True\n",
        encoding="utf-8",
    )
    (root / "web" / "app" / "items" / "[id]" / "page.tsx").write_text(
        "export default function ItemPage() {\n  return <div>Item</div>;\n}\n",
        encoding="utf-8",
    )
    (root / "docs" / "flows" / "diagrams" / "01-order-flow.mmd").write_text(
        "flowchart TD\n  Web --> API\n",
        encoding="utf-8",
    )
    (root / "docs" / "flows" / "README.md").write_text(
        "# Core Flows\n\nSee [Flow 01](./01-order-flow.md#key-locations \"Order flow\").\n",
        encoding="utf-8",
    )

    header = (
        "> **Code Wiki Baseline**: Verified against commit `a1b2c3d` (Updated: `2026-12-29`)."
        if english_header
        else "> **Code Wiki 基线**：基于提交 `a1b2c3d`（更新日期：`2026-12-29`）核验生成。"
    )
    (root / "docs" / "architecture.md").write_text(
        f"# System Architecture\n\n{header}\n\n"
        "```mermaid\nflowchart LR\n  Web --> OrderService\n```\n\n"
        "- Service: [service.py](../src/orders/service.py#L4-L6 \"symbol:OrderService.create_order\")\n",
        encoding="utf-8",
    )
    encoded_diag = quote("01-order-flow.mmd")
    (root / "docs" / "flows" / "01-order-flow.md").write_text(
        f"# Flow 01: Order Creation\n\n{header}\n\n"
        "```mermaid\nsequenceDiagram\n  Web->>API: POST /orders\n```\n\n"
        "## Key Locations\n"
        f"- Diagram: [mmd](./diagrams/{encoded_diag})\n"
        "- Dynamic route literal: [page](../../web/app/items/[id]/page.tsx#L1-L3)\n"
        "- Dynamic route encoded: [page2](../../web/app/items/%5Bid%5D/page.tsx#L2)\n",
        encoding="utf-8",
    )
    codemap = {
        "title": "Order Creation Flow",
        "id": "order_flow",
        "traces": [
            {
                "id": 1,
                "locations": [
                    {
                        "id": "1a",
                        "path": "src/orders/service.py",
                        "lineNumber": 5,
                        "symbol": "OrderService.create_order",
                    }
                ],
            }
        ],
    }
    (root / "docs" / "flows" / "codemaps" / "01-order-flow.json").write_text(
        json.dumps(codemap, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def test_zero_config_discovery_supports_chinese_and_english_baselines(
    tmp_path: Path,
) -> None:
    module = _load_module()

    cn_repo = tmp_path / "cn"
    _seed_default_repo(cn_repo, english_header=False)
    assert module.verify_paths(cn_repo, skip_git_check=True) == []

    en_repo = tmp_path / "en"
    _seed_default_repo(en_repo, english_header=True)
    assert module.verify_paths(en_repo, skip_git_check=True) == []


def test_custom_code_wiki_json_config_and_forbidden_patterns(tmp_path: Path) -> None:
    module = _load_module()
    (tmp_path / "handbook" / "guides").mkdir(parents=True)
    (tmp_path / "pkg").mkdir(parents=True)
    (tmp_path / "pkg" / "worker.py").write_text(
        "def run_job():\n    return 'ok'\n", encoding="utf-8"
    )
    (tmp_path / "handbook" / "overview.md").write_text(
        "# Overview\n\n"
        "> **Code Wiki Baseline**: commit `1234abc` (Date: `2026-12-29`)\n\n"
        "```mermaid\ngraph TD\n  A-->B\n```\n\n"
        "- Worker: [`run_job`](../pkg/worker.py#L1-L2)\n",
        encoding="utf-8",
    )
    (tmp_path / "handbook" / "guides" / "index.md").write_text(
        "# Guides\n\nLegacy endpoint: old-internal.corp.local\n",
        encoding="utf-8",
    )
    (tmp_path / ".code-wiki.json").write_text(
        json.dumps(
            {
                "core_pages": ["handbook/overview.md"],
                "support_files": ["handbook/guides/*.md"],
                "forbidden_patterns": [
                    {
                        "pattern": r"old-internal\.corp\.local",
                        "message": "禁止引用已下线的旧内网域名 old-internal.corp.local",
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    violations = module.verify_paths(tmp_path, skip_git_check=True)
    assert [v.rule for v in violations] == ["forbidden-pattern"]
    assert "old-internal.corp.local" in violations[0].message

    (tmp_path / "handbook" / "guides" / "index.md").write_text(
        "# Guides\n\nSee [overview](../overview.md).\n",
        encoding="utf-8",
    )
    assert module.verify_paths(tmp_path, skip_git_check=True) == []

    # 删除必选非通配 core_page 时必须 fail-closed 报 missing-target
    (tmp_path / "handbook" / "overview.md").unlink()
    missing_v = module.verify_paths(tmp_path, skip_git_check=True)
    assert any(v.rule == "missing-target" for v in missing_v)

    # 非法 JSON 配置文件必须 fail-closed 报 config-schema
    (tmp_path / ".code-wiki.json").write_text("{bad json", encoding="utf-8")
    cfg_v = module.verify_paths(tmp_path, skip_git_check=True)
    assert [v.rule for v in cfg_v] == ["config-schema"]


def test_empty_unconfigured_repo_fails_closed_with_guidance(tmp_path: Path) -> None:
    module = _load_module()
    violations = module.verify_paths(tmp_path, skip_git_check=True)
    assert [v.rule for v in violations] == ["missing-target"]
    assert ".code-wiki.json" in violations[0].message


def test_machine_paths_fences_links_and_codemap_boundaries(tmp_path: Path) -> None:
    module = _load_module()
    _seed_default_repo(tmp_path)

    arch = tmp_path / "docs" / "architecture.md"
    arch.write_text(
        "# System Architecture\n\n"
        "> **Code Wiki Baseline**: commit `a1b2c3d` (Updated: `2026-12-29`)\n\n"
        "````markdown\n"
        "```mermaid\nflowchart LR\n  Fake --> Diagram\n```\n"
        "- [fake](./does-not-exist.md)\n"
        "- Machine path in example: `/Users/alice/dev/repo/main.py`\n"
        "````\n\n"
        "- Directory link: [orders](../src/orders)\n"
        "- Out-of-range line: [service.py](../src/orders/service.py#L1-L99)\n"
        "- Escaped link: [../outside](../..//outside.txt)\n",
        encoding="utf-8",
    )
    violations = module.verify_paths(tmp_path, [arch], skip_git_check=True)
    rules = {v.rule for v in violations}
    assert "machine-path" in rules
    assert "mermaid-diagram" in rules
    assert "directory-link" in rules
    assert "line-anchor" in rules
    assert "repo-escape" in rules
    assert not any("does-not-exist.md" in v.message for v in violations)


def test_python_ast_implicit_explicit_and_nul_byte_handling(
    tmp_path: Path, monkeypatch
) -> None:
    module = _load_module()
    _seed_default_repo(tmp_path)

    svc_py = tmp_path / "src" / "orders" / "service.py"
    shifted = "\n".join([*(f"_PAD_{i} = {i}" for i in range(1, 25)), svc_py.read_text(encoding="utf-8")])
    svc_py.write_text(shifted, encoding="utf-8")

    # OrderService.create_order 原本在 L4-L6，插入 24 行后下移，显式 symbol 绑定必须捕获 ast-symbol-drift
    violations = module.verify_paths(tmp_path, skip_git_check=True)
    drift_files = {(v.path, v.rule) for v in violations}
    assert ("docs/architecture.md", "ast-symbol-drift") in drift_files
    assert ("docs/flows/codemaps/01-order-flow.json", "ast-symbol-drift") in drift_files

    # 显式 symbol 通过时豁免同行其他反引号常量的隐式冲突
    guide = tmp_path / "docs" / "flows" / "README.md"
    guide.write_text(
        "# Core Flows\n\n"
        '- [service.py](../../src/orders/service.py#L28-L30 "symbol:OrderService.create_order") '
        "bounded by `MAX_ORDER_ITEMS`\n",
        encoding="utf-8",
    )
    assert module.verify_paths(tmp_path, [guide], skip_git_check=True) == []

    # 含 NUL 字节或 Python 3.10 ValueError 必须转成 ast-parse 而非崩溃
    nul_py = tmp_path / "src" / "orders" / "broken.py"
    nul_py.write_bytes(b"x = 1\x00\n")
    real_parse = module.ast.parse

    def _py310_parse(source: str, *args, **kwargs):
        if "\x00" in source:
            raise ValueError("source code string cannot contain null bytes")
        return real_parse(source, *args, **kwargs)

    monkeypatch.setattr(module.ast, "parse", _py310_parse)
    guide.write_text(
        "# Core Flows\n\n- [broken.py](../../src/orders/broken.py#L1)\n",
        encoding="utf-8",
    )
    parse_v = module.verify_paths(tmp_path, [guide], skip_git_check=True)
    assert [v.rule for v in parse_v] == ["ast-parse"]


def test_source_drift_graded_warning_and_shallow_clone_compatibility(
    tmp_path: Path, monkeypatch
) -> None:
    module = _load_module()
    origin = tmp_path / "origin"
    _seed_default_repo(origin)

    subprocess.run(["git", "init"], cwd=origin, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=origin, check=True)
    subprocess.run(["git", "config", "user.name", "CI"], cwd=origin, check=True)
    subprocess.run(["git", "add", "."], cwd=origin, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=origin, check=True, capture_output=True)
    base_sha = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=origin, text=True
    ).strip()

    for md in (origin / "docs" / "architecture.md", origin / "docs" / "flows" / "01-order-flow.md"):
        md.write_text(md.read_text(encoding="utf-8").replace("a1b2c3d", base_sha), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=origin, check=True)
    subprocess.run(
        ["git", "commit", "-m", "pin baseline"], cwd=origin, check=True, capture_output=True
    )

    # 修改关联源码但不移动行号：默认 exit 0 + 输出 ::warning，--fail-on-drift 时 exit 1
    svc_py = origin / "src" / "orders" / "service.py"
    svc_py.write_text(
        svc_py.read_text(encoding="utf-8").replace("return True", "return bool(1)"),
        encoding="utf-8",
    )

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    proc_warn = subprocess.run(
        [sys.executable, str(VALIDATOR_PATH), "--root", str(origin)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_warn.returncode == 0, proc_warn.stdout + proc_warn.stderr
    assert "::warning file=docs/architecture.md" in proc_warn.stdout

    proc_strict = subprocess.run(
        [sys.executable, str(VALIDATOR_PATH), "--root", str(origin), "--fail-on-drift"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_strict.returncode == 1

    # 提交第二次变更并创建 --depth 1 浅克隆：不可达历史基线 SHA 不应误报 baseline-commit
    subprocess.run(["git", "add", "."], cwd=origin, check=True)
    subprocess.run(
        ["git", "commit", "-m", "code tweak"], cwd=origin, check=True, capture_output=True
    )
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "--depth", "1", origin.as_uri(), str(shallow)],
        check=True,
        capture_output=True,
    )
    assert module.verify_paths(shallow, skip_git_check=False) == []


def test_skill_md_frontmatter_sdo_and_zero_private_leakage() -> None:
    import re as _re

    skill_md = REPO_ROOT / "skills" / "code-wiki" / "SKILL.md"
    assert skill_md.is_file(), f"Missing SKILL.md: {skill_md}"
    text = skill_md.read_text(encoding="utf-8")

    assert text.startswith("---\n"), "SKILL.md must begin with YAML frontmatter"
    end_idx = text.find("\n---\n", 4)
    assert end_idx != -1, "SKILL.md frontmatter must be closed by ---"
    frontmatter = text[4:end_idx]
    assert len(frontmatter) <= 1024, "Frontmatter must be <= 1024 chars per agentskills.io"
    assert "\nname: code-wiki\n" in f"\n{frontmatter}\n"

    try:
        import yaml  # type: ignore[import-untyped]
    except ModuleNotFoundError:
        yaml = None

    if yaml is not None:
        meta = yaml.safe_load(frontmatter)
        assert isinstance(meta, dict)
        assert meta.get("name") == "code-wiki"
        desc = str(meta.get("description") or "")
        assert desc.startswith("Use when "), f"Description must start with 'Use when ': {desc!r}"
        assert "#L" in desc, "Description should preserve #L without YAML comment truncation"
    else:
        assert 'description: "Use when ' in frontmatter or "description: 'Use when " in frontmatter
        assert "#L" in frontmatter

    assert "python3 " in text and "verify_code_wiki_links.py" in text

    # 通用零知识安全扫描：禁止在公开仓库出现任何 RFC1918 私有网段 IPv4 或常见密钥令牌前缀
    rfc1918_re = _re.compile(
        r"\b(?:192\.168\.\d{1,3}\.\d{1,3}|10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"
    )
    secret_prefix_re = _re.compile(
        r"\b(?:ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16})\b"
    )
    for path in sorted(REPO_ROOT.rglob("*")):
        if (
            not path.is_file()
            or ".git" in path.parts
            or "__pycache__" in path.parts
            or ".superpowers" in path.parts
        ):
            continue
        content = path.read_text(encoding="utf-8", errors="ignore")
        assert not rfc1918_re.search(content), f"RFC1918 private IP found in {path}"
        assert not secret_prefix_re.search(content), f"Credential prefix found in {path}"


def test_install_script_supports_project_global_and_custom_targets(
    tmp_path: Path,
) -> None:
    installer = REPO_ROOT / "install.sh"
    assert installer.is_file(), f"Missing install.sh: {installer}"

    # 1. --project <repo>（即使调用者导出了污染的 CDPATH 且加了 --claude 也必须安全落盘）
    proj_parent = tmp_path / "proj_parent"
    proj_dir = proj_parent / "demo_project"
    proj_dir.mkdir(parents=True)
    env_cdpath = dict(os.environ, CDPATH=str(proj_parent))
    res_proj = subprocess.run(
        ["bash", str(installer), "--project", "demo_project", "--claude"],
        cwd=proj_parent,
        env=env_cdpath,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_proj.returncode == 0, res_proj.stdout + res_proj.stderr
    assert (proj_dir / ".agents" / "skills" / "code-wiki" / "SKILL.md").is_file()
    assert (proj_dir / ".claude" / "skills" / "code-wiki" / "SKILL.md").is_file()
    assert (
        proj_dir
        / ".agents"
        / "skills"
        / "code-wiki"
        / "scripts"
        / "verify_code_wiki_links.py"
    ).is_file()

    # 2. --global 安装至 $HOME/.agents/skills/code-wiki 与 $HOME/.gemini/config/skills/code-wiki
    fake_home = tmp_path / "fake_home"
    fake_home.mkdir()
    env = dict(os.environ, HOME=str(fake_home))
    res_global = subprocess.run(
        ["bash", str(installer), "--global"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_global.returncode == 0, res_global.stdout + res_global.stderr
    assert (fake_home / ".agents" / "skills" / "code-wiki" / "SKILL.md").is_file()
    assert (
        fake_home / ".gemini" / "config" / "skills" / "code-wiki" / "SKILL.md"
    ).is_file()

    # 3. --target <custom_dir> 显式目标路径安装
    custom_dir = tmp_path / "custom_skills" / "code-wiki"
    res_custom = subprocess.run(
        ["bash", str(installer), "--target", str(custom_dir)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_custom.returncode == 0, res_custom.stdout + res_custom.stderr
    assert (custom_dir / "SKILL.md").is_file()
    assert (custom_dir / "scripts" / "verify_code_wiki_links.py").is_file()

    # 4. 远程归档 URL 支持分支、Tag 与 Commit SHA（不得硬编码 refs/heads/）
    installer_text = installer.read_text(encoding="utf-8")
    assert "refs/heads/" not in installer_text
    assert "unset CDPATH" in installer_text

    # 5. 非法参数返回退出码 2
    res_bad = subprocess.run(
        ["bash", str(installer), "--unknown-flag"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res_bad.returncode == 2


def test_reusable_github_action_and_ci_workflow_contract() -> None:
    action_yml = REPO_ROOT / "action.yml"
    ci_yml = REPO_ROOT / ".github" / "workflows" / "ci.yml"
    assert action_yml.is_file(), f"Missing action.yml: {action_yml}"
    assert ci_yml.is_file(), f"Missing ci.yml: {ci_yml}"

    action_text = action_yml.read_text(encoding="utf-8")
    ci_text = ci_yml.read_text(encoding="utf-8")

    assert 'using: "composite"' in action_text or "using: composite" in action_text
    assert "verify_code_wiki_links.py" in action_text
    assert "uses: ./" in ci_text
    assert "permissions:" in ci_text and "contents: read" in ci_text

    try:
        import yaml  # type: ignore[import-untyped]
    except ModuleNotFoundError:
        yaml = None

    if yaml is not None:
        action_data = yaml.safe_load(action_text)
        assert isinstance(action_data, dict)
        inputs = action_data.get("inputs")
        assert isinstance(inputs, dict)
        assert {
            "root",
            "config",
            "paths",
            "fail-on-drift",
            "skip-git-check",
        } <= set(inputs.keys())

        runs = action_data.get("runs")
        assert isinstance(runs, dict) and runs.get("using") == "composite"
        for step in runs.get("steps") or []:
            assert isinstance(step, dict)
            run_script = str(step.get("run") or "")
            assert "${{ inputs." not in run_script, (
                "Pass inputs via env: variables instead of interpolating ${{ inputs.* }} in run:"
            )

        ci_data = yaml.safe_load(ci_text)
        assert isinstance(ci_data, dict) and "jobs" in ci_data
        assert ci_data.get("permissions") == {"contents": "read"}


def test_audit_hardening_edge_cases(tmp_path: Path) -> None:
    module = _load_module()

    # 1. repo_root 含 [v1] 方括号 + Next.js 字面 [id] 配置路径 + 条件块 AST 符号 + Codemap 禁词与本机路径
    bracket_repo = tmp_path / "repo-[v1]"
    (bracket_repo / "docs" / "[id]").mkdir(parents=True)
    (bracket_repo / "src" / "space dir").mkdir(parents=True)

    spaced_py = bracket_repo / "src" / "space dir" / "my worker.py"
    spaced_py.write_text(
        "import sys\nif sys.version_info >= (3, 10):\n    def guarded_fn() -> int:\n        return 1\n",
        encoding="utf-8",
    )
    doc_file = bracket_repo / "docs" / "[id]" / "arch.md"
    doc_file.write_text(
        "# Arch\n\n"
        "> **Code Wiki Baseline**: commit `1234abc` (Updated: `2026-12-29`)\n\n"
        "```mermaid\ngraph LR\n  A-->B\n```\n\n"
        '- Spaced & conditional symbol: [my worker.py](<../../src/space dir/my worker.py#L3-L4> "symbol:guarded_fn")\n',
        encoding="utf-8",
    )
    cm_file = bracket_repo / "docs" / "trace.json"
    cm_file.write_text(
        json.dumps(
            {
                "title": "Leaked /Users/bob/project and banned.old.host",
                "traces": [
                    {
                        "id": 1,
                        "locations": [
                            {
                                "id": "1a",
                                "path": "src/space dir/my worker.py",
                                "lineNumber": 3,
                                "symbol": "guarded_fn",
                            }
                        ],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    custom_cfg = bracket_repo / "custom-wiki.json"
    custom_cfg.write_text(
        json.dumps(
            {
                "core_pages": ["docs/[id]/arch.md"],
                "support_files": ["docs/*.json"],
                "forbidden_patterns": [
                    {"pattern": r"banned\.old\.host", "message": "Banned old host"}
                ],
            }
        ),
        encoding="utf-8",
    )

    cm_violations = module.verify_paths(
        bracket_repo, config_path=Path("custom-wiki.json"), skip_git_check=True
    )
    cm_rules = {v.rule for v in cm_violations}
    assert "machine-path" in cm_rules
    assert "forbidden-pattern" in cm_rules

    # 修复 Codemap title 后，CLI --config 应输出准确文件计数 (2 file(s) checked)
    cm_file.write_text(
        cm_file.read_text(encoding="utf-8").replace(
            "Leaked /Users/bob/project and banned.old.host", "Clean Codemap"
        ),
        encoding="utf-8",
    )
    cli_ok = subprocess.run(
        [
            sys.executable,
            str(VALIDATOR_PATH),
            "--root",
            str(bracket_repo),
            "--config",
            "custom-wiki.json",
            "--skip-git-check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_ok.returncode == 0, cli_ok.stdout + cli_ok.stderr
    assert "(2 file(s) checked, 0 violations)" in cli_ok.stdout

    # 2. 含空格文件名的未提交工作区修改必须触发 source-drift
    subprocess.run(["git", "init"], cwd=bracket_repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "ci@example.com"], cwd=bracket_repo, check=True
    )
    subprocess.run(["git", "config", "user.name", "CI"], cwd=bracket_repo, check=True)
    subprocess.run(["git", "add", "."], cwd=bracket_repo, check=True)
    subprocess.run(
        ["git", "commit", "-m", "init"],
        cwd=bracket_repo,
        check=True,
        capture_output=True,
    )
    real_sha = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=bracket_repo, text=True
    ).strip()
    doc_file.write_text(
        doc_file.read_text(encoding="utf-8").replace("1234abc", real_sha),
        encoding="utf-8",
    )
    subprocess.run(["git", "add", "."], cwd=bracket_repo, check=True)
    subprocess.run(
        ["git", "commit", "-m", "pin sha"],
        cwd=bracket_repo,
        check=True,
        capture_output=True,
    )

    spaced_py.write_text(
        spaced_py.read_text(encoding="utf-8").replace("return 1", "return 2"),
        encoding="utf-8",
    )
    _, drifts = module.verify_paths_detailed(
        bracket_repo, config_path=Path("custom-wiki.json"), skip_git_check=False
    )
    assert len(drifts) == 1 and drifts[0].rule == "source-drift"


def test_repository_dogfoods_its_own_living_code_wiki() -> None:
    import re as _re

    module = _load_module()
    cfg_path = REPO_ROOT / ".code-wiki.json"
    readme_en_path = REPO_ROOT / "README.md"
    readme_zh_path = REPO_ROOT / "README.zh-CN.md"
    assert cfg_path.is_file()
    assert (REPO_ROOT / "docs" / "architecture.md").is_file()
    assert readme_en_path.is_file()
    assert readme_zh_path.is_file(), "Missing Simplified Chinese README.zh-CN.md"

    cfg_data = json.loads(cfg_path.read_text(encoding="utf-8"))
    support_files = set(cfg_data.get("support_files") or [])
    assert {"README.md", "README.zh-CN.md"} <= support_files

    en_text = readme_en_path.read_text(encoding="utf-8")
    zh_text = readme_zh_path.read_text(encoding="utf-8")

    assert "[简体中文](./README.zh-CN.md)" in en_text
    en_without_switcher = en_text.replace("[简体中文](./README.zh-CN.md)", "")
    cjk_match = _re.search(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]", en_without_switcher)
    assert cjk_match is None, (
        f"README.md must be pure English (unexpected CJK char {cjk_match.group(0)!r})"
    )

    assert "[English](./README.md)" in zh_text
    for required_zh_heading in ("核心特性", "快速安装", "GitHub Action", ".code-wiki.json"):
        assert required_zh_heading in zh_text, f"Missing {required_zh_heading!r} in README.zh-CN.md"

    assert module.verify_paths(REPO_ROOT, skip_git_check=True) == []


def _extract_action_runner_script(action_text: str) -> str:
    import textwrap as _textwrap

    try:
        import yaml  # type: ignore[import-untyped]
    except ModuleNotFoundError:
        yaml = None

    if yaml is not None:
        data = yaml.safe_load(action_text)
        steps = ((data or {}).get("runs") or {}).get("steps") or []
        for step in reversed(steps):
            if isinstance(step, dict) and "VALIDATOR_SCRIPT" in (step.get("env") or {}):
                return str(step["run"])

    marker = "      run: |\n"
    idx = action_text.rfind(marker)
    assert idx != -1, "Could not locate composite runner 'run: |' block in action.yml"
    raw_block = action_text[idx + len(marker) :]
    block_lines: list[str] = []
    for line in raw_block.splitlines():
        if line.strip() and not line.startswith("        "):
            break
        block_lines.append(line)
    return _textwrap.dedent("\n".join(block_lines)) + "\n"


def test_unified_cli_installer_and_action_v02_features(tmp_path: Path) -> None:
    code_wiki_cli = REPO_ROOT / "skills" / "code-wiki" / "scripts" / "code_wiki.py"
    assert code_wiki_cli.is_file(), f"Missing unified CLI entrypoint: {code_wiki_cli}"
    assert os.access(code_wiki_cli, os.X_OK), f"code_wiki.py must be executable: {code_wiki_cli}"

    # 1. Seed a multi-language (TSX + Go + Python) temporary Git repository
    polyglot = tmp_path / "polyglot_repo"
    (polyglot / "web" / "app" / "dashboard").mkdir(parents=True)
    (polyglot / "cmd" / "server").mkdir(parents=True)
    (polyglot / "src" / "billing").mkdir(parents=True)

    (polyglot / "web" / "app" / "dashboard" / "page.tsx").write_text(
        "export interface DashboardProps {\n"
        "  title: string;\n"
        "}\n\n"
        "export default function DashboardPage(props: DashboardProps) {\n"
        "  return <section>{props.title}</section>;\n"
        "}\n",
        encoding="utf-8",
    )
    go_main = polyglot / "cmd" / "server" / "main.go"
    go_main.write_text(
        "package main\n\n"
        "type Server struct {\n"
        "\tPort int\n"
        "}\n\n"
        "func (s *Server) Start() error {\n"
        "\treturn nil\n"
        "}\n\n"
        "func main() {\n"
        "\tsrv := &Server{Port: 8080}\n"
        "\t_ = srv.Start()\n"
        "}\n",
        encoding="utf-8",
    )
    py_service = polyglot / "src" / "billing" / "service.py"
    py_service.write_text(
        "class BillingService:\n"
        "    def charge(self, cents: int) -> bool:\n"
        "        return cents > 0\n",
        encoding="utf-8",
    )

    subprocess.run(["git", "init"], cwd=polyglot, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "ci@example.com"], cwd=polyglot, check=True
    )
    subprocess.run(["git", "config", "user.name", "CI"], cwd=polyglot, check=True)
    subprocess.run(["git", "add", "."], cwd=polyglot, check=True)
    subprocess.run(
        ["git", "commit", "-m", "feat: seed polyglot repo"],
        cwd=polyglot,
        check=True,
        capture_output=True,
    )

    # Top-level --help exits 0; missing subcommand exits 2
    help_proc = subprocess.run(
        [sys.executable, str(code_wiki_cli), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_proc.returncode == 0, help_proc.stdout + help_proc.stderr
    for subcmd in ("verify", "scan", "init", "impact", "export"):
        assert subcmd in help_proc.stdout

    no_arg_proc = subprocess.run(
        [sys.executable, str(code_wiki_cli)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert no_arg_proc.returncode == 2

    # Subcommand 1: scan
    scan_proc = subprocess.run(
        [
            sys.executable,
            str(code_wiki_cli),
            "scan",
            "--root",
            str(polyglot),
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert scan_proc.returncode == 0, scan_proc.stdout + scan_proc.stderr
    scan_data = json.loads(scan_proc.stdout)
    lang_names = {item["language"] for item in scan_data["languages"]}
    assert {"TSX", "Go", "Python"} <= lang_names
    assert "cmd/server/main.go" in scan_data["symbol_map"]
    assert "web/app/dashboard/page.tsx" in scan_data["symbol_map"]
    assert "src/billing/service.py" in scan_data["symbol_map"]

    # Subcommand 2: init
    init_proc = subprocess.run(
        [sys.executable, str(code_wiki_cli), "init", "--root", str(polyglot)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert init_proc.returncode == 0, init_proc.stdout + init_proc.stderr
    assert (polyglot / ".code-wiki.json").is_file()
    assert (polyglot / "docs" / "architecture.md").is_file()

    subprocess.run(["git", "add", "."], cwd=polyglot, check=True)
    subprocess.run(
        ["git", "commit", "-m", "docs: bootstrap code wiki"],
        cwd=polyglot,
        check=True,
        capture_output=True,
    )

    # Subcommand 3: verify
    verify_proc = subprocess.run(
        [
            sys.executable,
            str(code_wiki_cli),
            "verify",
            "--root",
            str(polyglot),
            "--fail-on-drift",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert verify_proc.returncode == 0, verify_proc.stdout + verify_proc.stderr
    assert "0 violations" in verify_proc.stdout

    # Subcommand 4: impact
    orig_go = go_main.read_text(encoding="utf-8")
    go_main.write_text(orig_go.replace("Port: 8080", "Port: 9090"), encoding="utf-8")
    impact_proc = subprocess.run(
        [
            sys.executable,
            str(code_wiki_cli),
            "impact",
            "--root",
            str(polyglot),
            "--format",
            "json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert impact_proc.returncode == 0, impact_proc.stdout + impact_proc.stderr
    impact_data = json.loads(impact_proc.stdout)
    assert "docs/architecture.md" in impact_data["impacted_docs"]
    go_main.write_text(orig_go, encoding="utf-8")

    # Subcommand 5: export (default confidential vs --embed-source)
    portal_default = tmp_path / "portal-default.html"
    export_proc = subprocess.run(
        [
            sys.executable,
            str(code_wiki_cli),
            "export",
            "--root",
            str(polyglot),
            "--output",
            str(portal_default),
            "--no-cdn",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert export_proc.returncode == 0, export_proc.stdout + export_proc.stderr
    assert portal_default.is_file()
    default_html = portal_default.read_text(encoding="utf-8")
    assert '<script id="code-wiki-data"' in default_html
    assert "return cents > 0" not in default_html and "return cents &gt; 0" not in default_html

    portal_embedded = tmp_path / "portal-embedded.html"
    export_emb_proc = subprocess.run(
        [
            sys.executable,
            str(code_wiki_cli),
            "export",
            "--root",
            str(polyglot),
            "--output",
            str(portal_embedded),
            "--embed-source",
            "--no-cdn",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert export_emb_proc.returncode == 0, export_emb_proc.stdout + export_emb_proc.stderr
    emb_html = portal_embedded.read_text(encoding="utf-8")
    assert "return cents > 0" in emb_html or "return cents &gt; 0" in emb_html

    # 2. Installer copies all 5 scripts and installed code_wiki.py runs cleanly from /tmp
    installed_skill = tmp_path / "installed_code_wiki"
    inst_proc = subprocess.run(
        ["bash", str(REPO_ROOT / "install.sh"), "--target", str(installed_skill)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert inst_proc.returncode == 0, inst_proc.stdout + inst_proc.stderr
    assert (installed_skill / "SKILL.md").is_file()
    expected_scripts = {
        "code_wiki.py",
        "symbol_indexers.py",
        "verify_code_wiki_links.py",
        "repo_scanner.py",
        "wiki_portal.py",
    }
    installed_scripts = {
        p.name for p in (installed_skill / "scripts").glob("*.py") if p.is_file()
    }
    assert expected_scripts <= installed_scripts, (
        f"Missing installed scripts: {expected_scripts - installed_scripts}"
    )
    assert os.access(installed_skill / "scripts" / "code_wiki.py", os.X_OK)
    assert os.access(installed_skill / "scripts" / "verify_code_wiki_links.py", os.X_OK)

    run_cwd = Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())
    installed_verify = subprocess.run(
        [
            sys.executable,
            str(installed_skill / "scripts" / "code_wiki.py"),
            "verify",
            "--root",
            str(polyglot),
            "--fail-on-drift",
        ],
        cwd=run_cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    assert installed_verify.returncode == 0, (
        installed_verify.stdout + installed_verify.stderr
    )
    assert "0 violations" in installed_verify.stdout

    # 3. action.yml & ci.yml v0.2 contract + runtime behavior
    action_text = (REPO_ROOT / "action.yml").read_text(encoding="utf-8")
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(
        encoding="utf-8"
    )
    for new_input in ("impact-range:", "export-html:", "embed-source:"):
        assert new_input in action_text, f"Missing {new_input} in action.yml"

    try:
        import yaml  # type: ignore[import-untyped]
    except ModuleNotFoundError:
        yaml = None

    if yaml is not None:
        action_data = yaml.safe_load(action_text)
        inputs = action_data["inputs"]
        assert inputs["impact-range"].get("default") == ""
        assert inputs["export-html"].get("default") == ""
        assert str(inputs["embed-source"].get("default")).lower() == "false"
        for step in action_data["runs"]["steps"]:
            assert "${{ inputs." not in str(step.get("run") or "")

        ci_data = yaml.safe_load(ci_text)
        dogfood_steps = ci_data["jobs"]["dogfood-composite-action"]["steps"]
        action_steps = [s for s in dogfood_steps if s.get("uses") == "./"]
        assert len(action_steps) == 1
        dogfood_with = action_steps[0].get("with") or {}
        assert "export-html" in dogfood_with
        assert any(
            "code-wiki-portal.html" in str(s.get("run") or "") for s in dogfood_steps
        ), "dogfood-composite-action must assert that the exported HTML portal exists"
    else:
        assert "export-html:" in ci_text

    assert "code-wiki-portal.html" in ci_text

    # Execute action.yml's composite runner bash script end-to-end
    runner_script = _extract_action_runner_script(action_text)
    assert "${{ inputs." not in runner_script
    base_action_env = {
        **os.environ,
        "CODE_WIKI_CLI": str(code_wiki_cli),
        "VALIDATOR_SCRIPT": str(VALIDATOR_PATH),
        "INPUT_ROOT": str(polyglot),
        "INPUT_CONFIG": "",
        "INPUT_PATHS": "",
        "INPUT_FAIL_ON_DRIFT": "true",
        "INPUT_SKIP_GIT_CHECK": "false",
        "INPUT_IMPACT_RANGE": "",
        "INPUT_EXPORT_HTML": "",
        "INPUT_EMBED_SOURCE": "false",
    }

    # 3a. Invalid embed-source boolean fails closed with exit 2
    bad_bool_proc = subprocess.run(
        ["bash", "-c", runner_script],
        env={**base_action_env, "INPUT_EMBED_SOURCE": "yes"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_bool_proc.returncode == 2
    assert "embed-source" in bad_bool_proc.stderr

    # 3b. When verify fails, impact-range STILL writes GITHUB_STEP_SUMMARY table, export-html is skipped, exits 1
    orig_py = py_service.read_text(encoding="utf-8")
    py_service.write_text(
        orig_py.replace("return cents > 0", "return cents >= 1"), encoding="utf-8"
    )
    subprocess.run(["git", "add", "."], cwd=polyglot, check=True)
    subprocess.run(
        ["git", "commit", "-m", "feat: adjust charge threshold"],
        cwd=polyglot,
        check=True,
        capture_output=True,
    )
    summary_on_fail = tmp_path / "step_summary_fail.md"
    skipped_portal = tmp_path / "skipped-portal.html"
    fail_action_proc = subprocess.run(
        ["bash", "-c", runner_script],
        env={
            **base_action_env,
            "INPUT_IMPACT_RANGE": "HEAD~1..HEAD",
            "INPUT_EXPORT_HTML": str(skipped_portal),
            "GITHUB_STEP_SUMMARY": str(summary_on_fail),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert fail_action_proc.returncode == 1
    assert summary_on_fail.is_file()
    fail_summary_text = summary_on_fail.read_text(encoding="utf-8")
    assert "### Code Wiki Reverse Impact Report" in fail_summary_text
    assert "`docs/architecture.md`" in fail_summary_text
    assert "`src/billing/service.py`" in fail_summary_text
    assert not skipped_portal.exists()
    subprocess.run(
        ["git", "reset", "--hard", "HEAD~1"],
        cwd=polyglot,
        check=True,
        capture_output=True,
    )

    # 3c. When verify passes, degenerate impact-range "..." is non-fatal, writes summary, and exports HTML
    summary_on_pass = tmp_path / "step_summary_pass.md"
    action_portal = tmp_path / "action-portal.html"
    pass_action_proc = subprocess.run(
        ["bash", "-c", runner_script],
        env={
            **base_action_env,
            "GITHUB_ACTIONS": "true",
            "INPUT_IMPACT_RANGE": "...",
            "INPUT_EXPORT_HTML": str(action_portal),
            "INPUT_EMBED_SOURCE": "false",
            "GITHUB_STEP_SUMMARY": str(summary_on_pass),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert pass_action_proc.returncode == 0, (
        pass_action_proc.stdout + pass_action_proc.stderr
    )
    assert summary_on_pass.is_file()
    assert "### Code Wiki Reverse Impact Report" in summary_on_pass.read_text(
        encoding="utf-8"
    )
    assert action_portal.is_file()

    # 4. SKILL.md documents code_wiki.py 5-command lifecycle and 10 multi-language extensions
    skill_text = (REPO_ROOT / "skills" / "code-wiki" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    assert "code_wiki.py" in skill_text
    for ext in (".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs", ".java"):
        assert ext in skill_text, f"SKILL.md missing extension {ext}"


def test_v03_sync_mermaid_packaging_and_pages_template(tmp_path: Path) -> None:
    import shutil as _shutil

    module = _load_module()
    code_wiki_cli = REPO_ROOT / "skills" / "code-wiki" / "scripts" / "code_wiki.py"

    # 1. verify_paths catches [mermaid-syntax] in both .md fences and standalone .mmd files
    mmd_repo = tmp_path / "mermaid_repo"
    _seed_default_repo(mmd_repo, english_header=True)
    (mmd_repo / "docs" / "architecture.md").write_text(
        "# System Architecture\n\n"
        "> **Code Wiki Baseline**: Verified against commit `a1b2c3d` (Updated: `2026-12-29`).\n\n"
        "```mermaid\n"
        "flowchart TD\n"
        "  subgraph Core\n"
        "    A[Parse (AST)] --> B\n"
        "```\n\n"
        '- Service: [service.py](../src/orders/service.py#L4-L6 "symbol:OrderService.create_order")\n',
        encoding="utf-8",
    )
    (mmd_repo / "docs" / "flows" / "diagrams" / "01-order-flow.mmd").write_text(
        "flowchart LR\n"
        "  Step1[Load (Config)] --> Step2\n"
        "  subgraph Pipeline\n",
        encoding="utf-8",
    )

    mmd_violations = module.verify_paths(mmd_repo, skip_git_check=True)
    arch_mmd_v = [
        v
        for v in mmd_violations
        if v.path == "docs/architecture.md" and v.rule == "mermaid-syntax"
    ]
    standalone_mmd_v = [
        v
        for v in mmd_violations
        if v.path == "docs/flows/diagrams/01-order-flow.mmd"
        and v.rule == "mermaid-syntax"
    ]
    assert len(arch_mmd_v) >= 2, f"Expected >=2 mermaid-syntax errors in .md, got {arch_mmd_v}"
    assert any(v.line == 8 and "'A'" in v.message for v in arch_mmd_v)
    assert any(v.line == 7 and "subgraph" in v.message for v in arch_mmd_v)
    assert len(standalone_mmd_v) >= 2, (
        f"Expected >=2 mermaid-syntax errors in .mmd, got {standalone_mmd_v}"
    )
    assert any(v.line == 2 and "'Step1'" in v.message for v in standalone_mmd_v)
    assert any(v.line == 3 and "subgraph" in v.message for v in standalone_mmd_v)

    # Unclosed ```mermaid fence at EOF must report unclosed-fence without double-reporting mermaid-syntax
    unclosed_doc = mmd_repo / "docs" / "flows" / "README.md"
    unclosed_doc.write_text(
        "# Core Flows\n\n```mermaid\nflowchart TD\n  A[Parse (AST)] --> B\n",
        encoding="utf-8",
    )
    unclosed_v = module.verify_paths(mmd_repo, [unclosed_doc], skip_git_check=True)
    assert [v.rule for v in unclosed_v] == ["unclosed-fence"]

    # 2. code_wiki.py --version (0.3.0) and sync --check / sync --write CLI end-to-end
    ver_proc = subprocess.run(
        [sys.executable, str(code_wiki_cli), "--version"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ver_proc.returncode == 0, ver_proc.stdout + ver_proc.stderr
    assert ver_proc.stdout.strip() == "code-wiki 0.3.0"

    help_proc = subprocess.run(
        [sys.executable, str(code_wiki_cli), "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert help_proc.returncode == 0
    assert "{verify,scan,init,sync,impact,export}" in help_proc.stdout

    sync_repo = tmp_path / "sync_repo"
    _seed_default_repo(sync_repo, english_header=True)
    svc_file = sync_repo / "src" / "orders" / "service.py"
    pad = "\n".join(f"# pad {i}" for i in range(1, 11))
    svc_file.write_text(
        f"{pad}\n{svc_file.read_text(encoding='utf-8')}",
        encoding="utf-8",
    )

    check_fail = subprocess.run(
        [
            sys.executable,
            str(code_wiki_cli),
            "sync",
            "--root",
            str(sync_repo),
            "--check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check_fail.returncode == 1
    assert "out-of-sync" in check_fail.stdout

    write_ok = subprocess.run(
        [
            sys.executable,
            str(code_wiki_cli),
            "sync",
            "--root",
            str(sync_repo),
            "--write",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert write_ok.returncode == 0, write_ok.stdout + write_ok.stderr
    updated_arch = (sync_repo / "docs" / "architecture.md").read_text(encoding="utf-8")
    assert "`a1b2c3d`" in updated_arch, "sync --write must preserve baseline commit SHA"
    assert "#L15-L16" in updated_arch
    updated_cm = json.loads(
        (sync_repo / "docs" / "flows" / "codemaps" / "01-order-flow.json").read_text(
            encoding="utf-8"
        )
    )
    assert updated_cm["traces"][0]["locations"][0]["lineNumber"] == 15

    check_pass = subprocess.run(
        [
            sys.executable,
            str(code_wiki_cli),
            "sync",
            "--root",
            str(sync_repo),
            "--check",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert check_pass.returncode == 0, check_pass.stdout + check_pass.stderr
    assert "0 updates" in check_pass.stdout
    assert module.verify_paths(sync_repo, skip_git_check=True) == []

    # 3. Zero-duplication pyproject.toml + __init__.py + code_wiki_cli package + install.sh
    pkg_init = REPO_ROOT / "skills" / "code-wiki" / "scripts" / "__init__.py"
    pyproject_path = REPO_ROOT / "pyproject.toml"
    assert pkg_init.is_file(), f"Missing {pkg_init}"
    assert '__version__ = "0.3.0"' in pkg_init.read_text(encoding="utf-8")
    assert pyproject_path.is_file(), f"Missing {pyproject_path}"
    pyproject_text = pyproject_path.read_text(encoding="utf-8")

    try:
        import tomllib as _tomllib  # type: ignore[import-not-found]
    except ModuleNotFoundError:
        _tomllib = None

    if _tomllib is not None:
        pyproject_data = _tomllib.loads(pyproject_text)
        assert pyproject_data["build-system"]["build-backend"] == "setuptools.build_meta"
        assert "setuptools>=61.0" in pyproject_data["build-system"]["requires"]
        proj = pyproject_data["project"]
        assert proj["name"] == "code-wiki"
        assert proj["version"] == "0.3.0"
        assert proj["requires-python"] == ">=3.10"
        assert proj["dependencies"] == []
        assert proj["scripts"]["code-wiki"] == "code_wiki_cli.code_wiki:main"
        st_cfg = pyproject_data["tool"]["setuptools"]
        assert st_cfg["package-dir"] == {"code_wiki_cli": "skills/code-wiki/scripts"}
        assert st_cfg["packages"] == ["code_wiki_cli"]

    for expected_snippet in (
        'build-backend = "setuptools.build_meta"',
        '"setuptools>=61.0"',
        'name = "code-wiki"',
        'version = "0.3.0"',
        'requires-python = ">=3.10"',
        "dependencies = []",
        'code-wiki = "code_wiki_cli.code_wiki:main"',
        "skills/code-wiki/scripts",
    ):
        assert expected_snippet in pyproject_text, (
            f"Missing {expected_snippet!r} in pyproject.toml"
        )

    # Simulate installed code_wiki_cli package mapped from skills/code-wiki/scripts
    sim_site = tmp_path / "sim_site_packages"
    sim_pkg = sim_site / "code_wiki_cli"
    sim_pkg.mkdir(parents=True)
    for py_src in (REPO_ROOT / "skills" / "code-wiki" / "scripts").glob("*.py"):
        _shutil.copy2(py_src, sim_pkg / py_src.name)

    run_cwd = Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())
    pkg_env = {**os.environ, "PYTHONPATH": str(sim_site)}
    pkg_proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import code_wiki_cli\n"
                "from code_wiki_cli.code_wiki import main\n"
                "assert code_wiki_cli.__version__ == '0.3.0'\n"
                f"assert main(['sync', '--root', {str(sync_repo)!r}, '--check']) == 0\n"
                "raise SystemExit(main(['--version']))\n"
            ),
        ],
        cwd=run_cwd,
        env=pkg_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert pkg_proc.returncode == 0, pkg_proc.stdout + pkg_proc.stderr
    assert "code-wiki 0.3.0" in pkg_proc.stdout

    installed_v03 = tmp_path / "installed_v03_skill"
    inst_res = subprocess.run(
        ["bash", str(REPO_ROOT / "install.sh"), "--target", str(installed_v03)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert inst_res.returncode == 0, inst_res.stdout + inst_res.stderr
    for script_name in ("anchor_sync.py", "mermaid_linter.py", "__init__.py"):
        assert (installed_v03 / "scripts" / script_name).is_file(), (
            f"install.sh did not copy {script_name}"
        )
    assert os.access(installed_v03 / "scripts" / "anchor_sync.py", os.X_OK), (
        "install.sh must chmod +x anchor_sync.py"
    )

    # 4. action.yml check-sync, ci.yml dogfooding, examples/github-pages-wiki.yml, and SKILL.md
    action_text = (REPO_ROOT / "action.yml").read_text(encoding="utf-8")
    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "check-sync:" in action_text
    assert "INPUT_CHECK_SYNC:" in action_text
    assert 'check-sync: "true"' in ci_text or "check-sync: 'true'" in ci_text

    runner_script = _extract_action_runner_script(action_text)
    assert "${{ inputs." not in runner_script

    action_env = {
        **os.environ,
        "CODE_WIKI_CLI": str(code_wiki_cli),
        "VALIDATOR_SCRIPT": str(VALIDATOR_PATH),
        "INPUT_ROOT": str(sync_repo),
        "INPUT_CONFIG": "",
        "INPUT_PATHS": "",
        "INPUT_FAIL_ON_DRIFT": "false",
        "INPUT_SKIP_GIT_CHECK": "true",
        "INPUT_CHECK_SYNC": "false",
        "INPUT_IMPACT_RANGE": "",
        "INPUT_EXPORT_HTML": "",
        "INPUT_EMBED_SOURCE": "false",
    }

    bad_sync_bool = subprocess.run(
        ["bash", "-c", runner_script],
        env={**action_env, "INPUT_CHECK_SYNC": "invalid"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_sync_bool.returncode == 2
    assert "check-sync" in bad_sync_bool.stderr

    # Overlapping untrimmed explicit span (#L1-L16) passes verify alone, but fails when check-sync=true
    (sync_repo / "docs" / "architecture.md").write_text(
        updated_arch.replace("#L15-L16", "#L1-L16"),
        encoding="utf-8",
    )
    untrimmed_ok = subprocess.run(
        ["bash", "-c", runner_script],
        env={**action_env, "INPUT_CHECK_SYNC": "false"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert untrimmed_ok.returncode == 0, untrimmed_ok.stdout + untrimmed_ok.stderr

    blocked_html = tmp_path / "blocked-by-sync.html"
    untrimmed_fail = subprocess.run(
        ["bash", "-c", runner_script],
        env={
            **action_env,
            "INPUT_CHECK_SYNC": "true",
            "INPUT_EXPORT_HTML": str(blocked_html),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert untrimmed_fail.returncode == 1
    assert not blocked_html.exists()

    (sync_repo / "docs" / "architecture.md").write_text(updated_arch, encoding="utf-8")
    synced_html = tmp_path / "synced-ok.html"
    synced_ok = subprocess.run(
        ["bash", "-c", runner_script],
        env={
            **action_env,
            "INPUT_CHECK_SYNC": "true",
            "INPUT_EXPORT_HTML": str(synced_html),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert synced_ok.returncode == 0, synced_ok.stdout + synced_ok.stderr
    assert synced_html.is_file()

    pages_wf = REPO_ROOT / "examples" / "github-pages-wiki.yml"
    assert pages_wf.is_file(), f"Missing {pages_wf}"
    pages_text = pages_wf.read_text(encoding="utf-8")
    for required_token in (
        "changxiaoyangbrain/code-wiki@v1",
        "${{ runner.temp }}/wiki-site/index.html",
        "actions/configure-pages@v5",
        "actions/upload-pages-artifact@v3",
        "actions/deploy-pages@v4",
        "contents: read",
        "pages: write",
        "id-token: write",
        "embed-source",
    ):
        assert required_token in pages_text, (
            f"Missing {required_token!r} in examples/github-pages-wiki.yml"
        )

    before_jobs, _, after_jobs = pages_text.partition("\njobs:\n")
    assert "contents: read" in before_jobs
    assert "pages: write" not in before_jobs, (
        "pages: write must be scoped to deploy-wiki job, not workflow-level"
    )
    assert "id-token: write" not in before_jobs, (
        "id-token: write must be scoped to deploy-wiki job, not workflow-level"
    )
    _, _, deploy_section = after_jobs.partition("  deploy-wiki:\n")
    assert "pages: write" in deploy_section and "id-token: write" in deploy_section

    try:
        import yaml  # type: ignore[import-untyped]
    except ModuleNotFoundError:
        yaml = None

    if yaml is not None:
        action_data = yaml.safe_load(action_text)
        assert str(action_data["inputs"]["check-sync"].get("default")).lower() == "false"
        for step in action_data["runs"]["steps"]:
            assert "${{ inputs." not in str(step.get("run") or "")
        pages_data = yaml.safe_load(pages_text)
        assert isinstance(pages_data, dict) and "jobs" in pages_data
        assert pages_data.get("permissions") == {"contents": "read"}, (
            "Workflow-level permissions must be strictly contents: read"
        )
        deploy_perms = pages_data["jobs"]["deploy-wiki"].get("permissions")
        assert deploy_perms == {"pages": "write", "id-token": "write"}, (
            "pages: write and id-token: write must be scoped to deploy-wiki job"
        )

    # Dynamic prog name: "code-wiki" for console entrypoint vs "code_wiki.py" for script invocation
    prog_proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys\n"
                "from code_wiki_cli.code_wiki import build_parser\n"
                "sys.argv[0] = '/usr/local/bin/code-wiki'\n"
                "assert build_parser().prog == 'code-wiki', build_parser().prog\n"
                "sys.argv[0] = 'skills/code-wiki/scripts/code_wiki.py'\n"
                "assert build_parser().prog == 'code_wiki.py', build_parser().prog\n"
            ),
        ],
        cwd=run_cwd,
        env=pkg_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert prog_proc.returncode == 0, prog_proc.stdout + prog_proc.stderr

    skill_text = (REPO_ROOT / "skills" / "code-wiki" / "SKILL.md").read_text(
        encoding="utf-8"
    )
    for skill_token in (
        "sync",
        "--write",
        "--check",
        "mermaid-syntax",
        "uvx --from git+https://github.com/changxiaoyangbrain/code-wiki code-wiki",
    ):
        assert skill_token in skill_text, f"Missing {skill_token!r} in SKILL.md"


class _StdlibMonkeyPatch:
    _MISSING = object()

    def __init__(self) -> None:
        self._undo: list[tuple[str, tuple[object, ...]]] = []

    def setenv(self, name: str, value: str) -> None:
        prev = os.environ.get(name, self._MISSING)
        self._undo.append(("env", (name, prev)))
        os.environ[name] = str(value)

    def setattr(self, target: object, name: str, value: object) -> None:
        prev = getattr(target, name, self._MISSING)
        self._undo.append(("attr", (target, name, prev)))
        setattr(target, name, value)

    def undo(self) -> None:
        while self._undo:
            kind, payload = self._undo.pop()
            if kind == "env":
                key, prev = payload
                if prev is self._MISSING:
                    os.environ.pop(str(key), None)
                else:
                    os.environ[str(key)] = str(prev)
            elif kind == "attr":
                obj, attr, prev = payload
                if prev is self._MISSING:
                    delattr(obj, str(attr))
                else:
                    setattr(obj, str(attr), prev)


def run_stdlib_selftest() -> int:
    this_file = Path(__file__).resolve()
    discovered: list[tuple[str, object]] = [
        (name, obj)
        for name, obj in list(globals().items())
        if name.startswith("test_") and callable(obj)
    ]

    failures = 0
    for test_file in sorted((REPO_ROOT / "tests").glob("test_*.py")):
        resolved = test_file.resolve()
        if resolved == this_file:
            continue
        mod_name = test_file.stem
        try:
            spec = importlib.util.spec_from_file_location(mod_name, resolved)
            if spec is None or spec.loader is None:
                raise RuntimeError(f"Unable to load test spec for {resolved}")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001
            failures += 1
            print(f"FAIL {mod_name}")
            traceback.print_exc()
            continue

        for name, obj in vars(mod).items():
            if name.startswith("test_") and callable(obj):
                discovered.append((f"{mod_name}::{name}", obj))

    if not discovered and failures == 0:
        print("❌ No test_* functions discovered")
        return 1

    for name, fn in discovered:
        sig = inspect.signature(fn)  # type: ignore[arg-type]
        mp = _StdlibMonkeyPatch()
        try:
            with tempfile.TemporaryDirectory() as td:
                kwargs: dict[str, object] = {}
                for param in sig.parameters:
                    if param == "tmp_path":
                        kwargs[param] = Path(td)
                    elif param == "monkeypatch":
                        kwargs[param] = mp
                    else:
                        raise RuntimeError(f"Unsupported fixture {param!r} in {name}")
                fn(**kwargs)  # type: ignore[operator]
            print(f"PASS {name}")
        except Exception:  # noqa: BLE001
            failures += 1
            print(f"FAIL {name}")
            traceback.print_exc()
        finally:
            mp.undo()

    total = len(discovered) + (failures if not discovered else 0)
    if failures:
        print(f"❌ Self-test failed: {failures}/{max(total, failures)} failed")
        return 1
    print(f"✅ Self-test passed ({total}/{total} passed)")
    return 0


if __name__ == "__main__":
    sys.exit(run_stdlib_selftest())
