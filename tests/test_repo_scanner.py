#!/usr/bin/env python3
"""Unit and integration tests for cold-start repository scanner & bootstrapper."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "code-wiki" / "scripts"
SCANNER_PATH = SCRIPTS_DIR / "repo_scanner.py"
VALIDATOR_PATH = SCRIPTS_DIR / "verify_code_wiki_links.py"


def _load_module(name: str, path: Path):
    scripts_str = str(SCRIPTS_DIR)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    if not path.is_file():
        raise ModuleNotFoundError(f"No module named {name!r} (missing {path})")
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _load_scanner():
    return _load_module("repo_scanner", SCANNER_PATH)


def _load_validator():
    return _load_module("verify_code_wiki_links", VALIDATOR_PATH)


def _git_init_and_commit(repo: Path, message: str = "initial commit") -> str:
    subprocess.run(["git", "init"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.email", "ci@example.com"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.name", "CI"],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", message],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    return subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=repo, text=True
    ).strip()


def test_scan_respects_gitignore_ranks_entrypoints_and_extracts_multilang_symbols(
    tmp_path: Path,
) -> None:
    scanner = _load_scanner()

    repo = tmp_path / "polyglot_repo"
    (repo / "ignored_dir").mkdir(parents=True)
    (repo / "src" / "api").mkdir(parents=True)
    (repo / "web" / "app" / "orders" / "[id]").mkdir(parents=True)
    (repo / "cmd" / "server").mkdir(parents=True)

    (repo / ".gitignore").write_text("ignored_dir/\n", encoding="utf-8")
    (repo / "ignored_dir" / "secret_worker.py").write_text(
        "def leaked_ignored_symbol() -> None:\n    pass\n",
        encoding="utf-8",
    )
    (repo / "src" / "api" / "routes.py").write_text(
        "class OrderRouter:\n"
        "    def list_orders(self) -> list[str]:\n"
        "        return ['ord-1']\n"
        "\n"
        "def health_check() -> bool:\n"
        "    return True\n",
        encoding="utf-8",
    )
    (repo / "web" / "app" / "orders" / "[id]" / "page.tsx").write_text(
        "export interface OrderPageProps {\n"
        "  id: string;\n"
        "}\n"
        "\n"
        "export default function OrderDetailPage(props: OrderPageProps) {\n"
        "  return <main>{props.id}</main>;\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "cmd" / "server" / "main.go").write_text(
        "package main\n"
        "\n"
        "type Server struct {\n"
        "    Port int\n"
        "}\n"
        "\n"
        "func (s *Server) Start() error {\n"
        "    return nil\n"
        "}\n"
        "\n"
        "func main() {\n"
        "    srv := &Server{Port: 8080}\n"
        "    _ = srv.Start()\n"
        "}\n",
        encoding="utf-8",
    )

    sha = _git_init_and_commit(repo)

    # Create an additional empty ignored directory to ensure it never leaks into top_directories
    (repo / "ignored_empty").mkdir()
    (repo / ".gitignore").write_text("ignored_dir/\nignored_empty/\n", encoding="utf-8")

    report = scanner.scan_repository(repo)
    expected_keys = {
        "repo_name",
        "commit_sha",
        "has_git_commit",
        "total_files",
        "languages",
        "top_directories",
        "existing_docs",
        "entrypoints",
        "symbol_map",
    }
    assert expected_keys <= set(report.keys())
    assert report["repo_name"] == "polyglot_repo"
    assert report["commit_sha"] == sha
    assert report["has_git_commit"] is True
    assert report["total_files"] == 4  # .gitignore + 3 source files

    top_dir_names = [d["path"] for d in report["top_directories"]]
    assert "ignored_dir" not in top_dir_names
    assert "ignored_empty" not in top_dir_names
    assert {"cmd", "src", "web"} <= set(top_dir_names)

    lang_by_name = {entry["language"]: entry for entry in report["languages"]}
    assert lang_by_name["Python"]["files"] == 1
    assert lang_by_name["Python"]["lines"] == 6
    assert lang_by_name["TSX"]["files"] == 1
    assert lang_by_name["TSX"]["lines"] == 7
    assert lang_by_name["Go"]["files"] == 1
    assert lang_by_name["Go"]["lines"] == 14

    entrypoint_paths = [ep["path"] for ep in report["entrypoints"]]
    assert entrypoint_paths[0] == "cmd/server/main.go"
    assert "web/app/orders/[id]/page.tsx" in entrypoint_paths
    assert "src/api/routes.py" in entrypoint_paths
    assert not any("ignored_dir" in p for p in entrypoint_paths)

    sym_map = report["symbol_map"]
    assert "ignored_dir/secret_worker.py" not in sym_map

    py_syms = {s["name"]: s["anchor"] for s in sym_map["src/api/routes.py"]}
    assert py_syms["OrderRouter"] == "L1-L3"
    assert py_syms["OrderRouter.list_orders"] == "L2-L3"
    assert py_syms["health_check"] == "L5-L6"

    tsx_syms = {
        s["name"]: s["anchor"] for s in sym_map["web/app/orders/[id]/page.tsx"]
    }
    assert tsx_syms["OrderPageProps"] == "L1-L3"
    assert tsx_syms["OrderDetailPage"] == "L5-L7"

    go_syms = {s["name"]: s["anchor"] for s in sym_map["cmd/server/main.go"]}
    assert go_syms["Server"] == "L3-L5"
    assert go_syms["Server.Start"] == "L7-L9"
    assert go_syms["main"] == "L11-L14"

    md_text = scanner.format_scan_markdown(report)
    assert sha in md_text
    assert "ignored_dir" not in md_text
    assert "leaked_ignored_symbol" not in md_text
    assert "Python" in md_text and "TSX" in md_text and "Go" in md_text
    assert "cmd/server/main.go" in md_text
    assert "web/app/orders/[id]/page.tsx" in md_text
    assert "src/api/routes.py" in md_text
    assert "L11-L14" in md_text and "L5-L7" in md_text and "L2-L3" in md_text

    json_out = tmp_path / "scan_report.json"
    rc_json = scanner.run_scan_cli(
        ["--root", str(repo), "--format", "json", "--output", str(json_out)]
    )
    assert rc_json == 0
    parsed_json = json.loads(json_out.read_text(encoding="utf-8"))
    assert parsed_json["commit_sha"] == sha
    assert "ignored_dir/secret_worker.py" not in parsed_json["symbol_map"]

    md_out = tmp_path / "scan_report.md"
    rc_md = scanner.run_scan_cli(
        ["--root", str(repo), "--format", "markdown", "--output", str(md_out)]
    )
    assert rc_md == 0
    assert sha in md_out.read_text(encoding="utf-8")


def test_init_creates_passing_wiki_skips_dirty_legacy_readme_and_enforces_force_guard(
    tmp_path: Path,
) -> None:
    scanner = _load_scanner()
    validator = _load_validator()

    repo = tmp_path / "legacy_repo"
    (repo / "src" / "api").mkdir(parents=True)
    (repo / "web" / "app" / "orders" / "[id]").mkdir(parents=True)

    (repo / "src" / "api" / "routes.py").write_text(
        "class OrderController:\n"
        "    def get_order(self, order_id: str) -> dict[str, str]:\n"
        "        return {'id': order_id}\n",
        encoding="utf-8",
    )
    (repo / "web" / "app" / "orders" / "[id]" / "page.tsx").write_text(
        "export default function OrderView() {\n"
        "  return <section>Order</section>;\n"
        "}\n",
        encoding="utf-8",
    )
    # Dirty legacy README with a bare directory link that violates directory-link rule
    (repo / "README.md").write_text(
        "# Legacy Repo\n\nBrowse [docs](./docs/) for old notes.\n",
        encoding="utf-8",
    )
    # Clean companion README with valid file anchor link
    (repo / "README.clean.md").write_text(
        "# Clean Guide\n\nSee [routes.py](./src/api/routes.py#L1-L3).\n",
        encoding="utf-8",
    )

    sha = _git_init_and_commit(repo)

    created = scanner.init_code_wiki(repo)
    cfg_path = repo / ".code-wiki.json"
    arch_path = repo / "docs" / "architecture.md"
    assert [p.resolve() for p in created] == [cfg_path.resolve(), arch_path.resolve()]
    assert cfg_path.is_file()
    assert arch_path.is_file()

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert cfg["core_pages"] == [
        "docs/architecture.md",
        "docs/flows/[0-9][0-9]-*.md",
    ]
    support_files = cfg["support_files"]
    assert "README.clean.md" in support_files
    assert "README.md" not in support_files
    assert "docs/flows/README*.md" in support_files
    assert "docs/flows/diagrams/*.mmd" in support_files
    assert "docs/flows/codemaps/*.json" in support_files

    arch_text = arch_path.read_text(encoding="utf-8")
    assert f"`{sha}`" in arch_text
    assert "```mermaid" in arch_text and "flowchart TB" in arch_text
    assert "symbol:" in arch_text

    assert validator.verify_paths(repo, fail_on_drift=True) == []

    # Re-running without --force must refuse atomically (library + CLI)
    sentinel_comment = "\n<!-- user customization sentinel -->\n"
    arch_path.write_text(arch_text + sentinel_comment, encoding="utf-8")

    raised = False
    try:
        scanner.init_code_wiki(repo, force=False)
    except FileExistsError:
        raised = True
    assert raised, "Expected FileExistsError when force=False"
    assert sentinel_comment in arch_path.read_text(encoding="utf-8")

    rc_refused = scanner.run_init_cli(["--root", str(repo)])
    assert rc_refused == 1
    assert sentinel_comment in arch_path.read_text(encoding="utf-8")

    # Partial existence (only docs/architecture.md exists) must also refuse without writing .code-wiki.json
    cfg_path.unlink()
    rc_partial = scanner.run_init_cli(["--root", str(repo)])
    assert rc_partial == 1
    assert not cfg_path.exists()
    assert sentinel_comment in arch_path.read_text(encoding="utf-8")

    # Re-running with --force must overwrite cleanly and pass strict verification
    rc_forced = scanner.run_init_cli(["--root", str(repo), "--force"])
    assert rc_forced == 0
    assert cfg_path.is_file()
    assert sentinel_comment not in arch_path.read_text(encoding="utf-8")
    assert validator.verify_paths(repo, fail_on_drift=True) == []


def test_init_handles_non_git_empty_and_special_char_directories(
    tmp_path: Path,
) -> None:
    scanner = _load_scanner()
    validator = _load_validator()

    repo = tmp_path / "non_git_special"
    (repo / "my-service (v2)").mkdir(parents=True)

    created = scanner.init_code_wiki(repo)
    assert len(created) == 2

    arch_path = repo / "docs" / "architecture.md"
    arch_text = arch_path.read_text(encoding="utf-8")

    assert "`0000000`" in arch_text
    assert "```mermaid\nflowchart TB" in arch_text
    assert '["my-service (v2)"]' in arch_text
    assert "[my-service (v2)]" not in arch_text
    assert validator.verify_paths(repo, skip_git_check=True) == []


def test_non_git_vendor_exclusion_spaced_links_cli_and_self_check_guard(
    tmp_path: Path, monkeypatch
) -> None:
    scanner = _load_scanner()
    validator = _load_validator()

    repo = tmp_path / "rust_and_java"
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / ".venv" / "lib").mkdir(parents=True)
    (repo / "target" / "debug").mkdir(parents=True)
    (repo / "my-service (v2)" / "src").mkdir(parents=True)
    (repo / "java-core" / "src").mkdir(parents=True)

    (repo / "node_modules" / "pkg" / "index.js").write_text(
        "export function vendorLeak() { return 1; }\n", encoding="utf-8"
    )
    (repo / ".venv" / "lib" / "site.py").write_text(
        "def venv_leak():\n    return 1\n", encoding="utf-8"
    )
    (repo / "target" / "debug" / "build.rs").write_text(
        "pub fn build_leak() {}\n", encoding="utf-8"
    )
    (repo / "my-service (v2)" / "src" / "lib.rs").write_text(
        "pub struct Engine {\n"
        "    pub workers: usize,\n"
        "}\n"
        "\n"
        "impl Engine {\n"
        "    pub fn run(&self) -> bool {\n"
        "        true\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "java-core" / "src" / "Dispatcher.java").write_text(
        "public class Dispatcher {\n"
        "    public void dispatch(String job) {\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    capped = scanner.scan_repository(repo, max_files=1)
    assert capped["has_git_commit"] is False
    assert capped["commit_sha"] == "0000000"
    assert capped["total_files"] == 2
    assert len(capped["symbol_map"]) == 1
    top_dirs = {d["path"] for d in capped["top_directories"]}
    assert top_dirs == {"my-service (v2)", "java-core"}

    # Subprocess execution from /tmp verifies Any-CWD execution & __main__ dispatch
    proc_scan = subprocess.run(
        [
            sys.executable,
            str(SCANNER_PATH),
            "scan",
            "--root",
            str(repo),
            "--format",
            "json",
        ],
        cwd="/tmp",
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_scan.returncode == 0, proc_scan.stdout + proc_scan.stderr
    cli_report = json.loads(proc_scan.stdout)
    assert "my-service (v2)/src/lib.rs" in cli_report["symbol_map"]
    assert "java-core/src/Dispatcher.java" in cli_report["symbol_map"]

    proc_init = subprocess.run(
        [sys.executable, str(SCANNER_PATH), "init", "--root", str(repo)],
        cwd="/tmp",
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc_init.returncode == 0, proc_init.stdout + proc_init.stderr
    assert validator.verify_paths(repo, skip_git_check=True) == []

    # Post-init self-check failure must raise RuntimeError
    bad_repo = tmp_path / "self_check_fail"
    bad_repo.mkdir()
    FakeViolation = validator.Violation
    monkeypatch.setattr(
        scanner,
        "verify_paths",
        lambda *args, **kwargs: [
            FakeViolation("docs/architecture.md", 1, "synthetic-rule", "forced failure")
        ],
    )
    runtime_raised = False
    try:
        scanner.init_code_wiki(bad_repo)
    except RuntimeError as exc:
        runtime_raised = True
        assert "synthetic-rule" in str(exc)
    assert runtime_raised, "Expected RuntimeError when post-init verify_paths finds violations"


def test_init_handles_nextjs_home_segment_and_hash_filenames(tmp_path: Path) -> None:
    scanner = _load_scanner()
    validator = _load_validator()

    repo = tmp_path / "nextjs_app"
    (repo / "web" / "app" / "home" / "dashboard").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    (repo / "web" / "app" / "home" / "dashboard" / "page.tsx").write_text(
        "export default function HomeDashboardPage() {\n"
        "  return <div>Home Dashboard</div>;\n"
        "}\n",
        encoding="utf-8",
    )
    (repo / "src" / "c#bridge.py").write_text(
        "def bridge_call() -> int:\n    return 42\n",
        encoding="utf-8",
    )

    created = scanner.init_code_wiki(repo)
    assert len(created) == 2
    assert validator.verify_paths(repo, skip_git_check=True) == []


def test_init_skips_syntax_broken_python_entrypoints_and_gitignored_root_readmes(
    tmp_path: Path,
) -> None:
    scanner = _load_scanner()
    validator = _load_validator()

    repo = tmp_path / "cookiecutter_style_repo"
    (repo / "src").mkdir(parents=True)
    (repo / ".gitignore").write_text("README.local.md\n", encoding="utf-8")
    (repo / "README.md").write_text(
        "# Tracked Readme\n\nValid tracked overview.\n",
        encoding="utf-8",
    )
    (repo / "README.local.md").write_text(
        "# Local Developer Scratch Notes\n\nShould stay gitignored.\n",
        encoding="utf-8",
    )
    # High-priority entrypoint filename (`app.py`) with Jinja template syntax invalid in Python AST
    (repo / "src" / "app.py").write_text(
        "def {{ cookiecutter.entrypoint_name }}():\n"
        "    return True\n",
        encoding="utf-8",
    )
    (repo / "src" / "service.py").write_text(
        "class OrderService:\n"
        "    def process(self) -> bool:\n"
        "        return True\n",
        encoding="utf-8",
    )

    _git_init_and_commit(repo)

    created = scanner.init_code_wiki(repo)
    assert len(created) == 2

    cfg = json.loads((repo / ".code-wiki.json").read_text(encoding="utf-8"))
    assert "README.md" in cfg["support_files"]
    assert "README.local.md" not in cfg["support_files"]

    arch_md = (repo / "docs" / "architecture.md").read_text(encoding="utf-8")
    assert "src/app.py" not in arch_md
    assert "src/service.py" in arch_md

    # Simulating a clean CI checkout where gitignored README.local.md is absent must still pass
    (repo / "README.local.md").unlink()
    assert validator.verify_paths(repo, fail_on_drift=True) == []

    # Repo where the ONLY source file is a syntax-broken template must also pass init self-check
    only_broken = tmp_path / "only_broken_template"
    only_broken.mkdir()
    (only_broken / "main.py").write_text(
        "def {{ cookiecutter.fn }}():\n    pass\n",
        encoding="utf-8",
    )
    assert len(scanner.init_code_wiki(only_broken)) == 2
    assert validator.verify_paths(only_broken, skip_git_check=True) == []


def test_quote_mermaid_label_escapes_trailing_backslash_directory(
    tmp_path: Path,
) -> None:
    scanner = _load_scanner()
    validator = _load_validator()

    quoted = scanner._quote_mermaid_label("dir_with_trailing_\\")
    assert "\\" not in quoted, f"Raw backslash must be HTML-escaped in Mermaid label: {quoted!r}"
    assert "&#92;" in quoted

    repo = tmp_path / "posix_backslash_repo"
    bs_dir = repo / "pkg_bs\\"
    bs_dir.mkdir(parents=True)
    (bs_dir / "worker.py").write_text(
        "def run_worker() -> int:\n    return 1\n",
        encoding="utf-8",
    )
    created = scanner.init_code_wiki(repo)
    assert len(created) == 2
    assert validator.verify_paths(repo, skip_git_check=True) == []



