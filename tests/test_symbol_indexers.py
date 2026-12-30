#!/usr/bin/env python3
"""Multi-language zero-dependency symbol engine & validator integration tests."""

from __future__ import annotations

import importlib
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "code-wiki" / "scripts"
VALIDATOR_PATH = SCRIPTS_DIR / "verify_code_wiki_links.py"


def _load_symbol_indexers():
    scripts_str = str(SCRIPTS_DIR)
    if scripts_str not in sys.path:
        sys.path.insert(0, scripts_str)
    return importlib.import_module("symbol_indexers")


def _load_validator():
    spec = importlib.util.spec_from_file_location("verify_code_wiki_links", VALIDATOR_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_typescript_tsx_symbols_and_object_return_types(tmp_path: Path) -> None:
    si = _load_symbol_indexers()

    expected_exts = {
        ".py",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
    }
    assert si.SUPPORTED_SYMBOL_EXTENSIONS == frozenset(expected_exts)
    for ext in expected_exts:
        assert si.supports_symbol_indexing(Path(f"sample{ext}"))
    for non_ext in (".md", ".json", ".mmd", ".yaml", ".txt"):
        assert not si.supports_symbol_indexing(Path(f"sample{non_ext}"))

    tsx_file = tmp_path / "order.tsx"
    tsx_file.write_text(
        "// Order module\n"
        "export async function fetchOrder<T extends { id: string }>(\n"
        "  opts: { retry: boolean }\n"
        "): Promise<{ ok: boolean }> {\n"
        "  return { ok: opts.retry };\n"
        "}\n"
        "\n"
        "@Injectable()\n"
        "export class OrderController {\n"
        "  async create(payload: { item: string }): Promise<{ id: string }> {\n"
        "    return { id: payload.item };\n"
        "  }\n"
        "\n"
        "  get count(): number {\n"
        "    return 1;\n"
        "  }\n"
        "\n"
        "  arrow = () => {\n"
        "    return 'ready';\n"
        "  };\n"
        "}\n"
        "\n"
        "export interface OrderDto {\n"
        "  id: string;\n"
        "}\n"
        "\n"
        "export type OrderId = string & {\n"
        '  readonly __brand: "OrderId";\n'
        "};\n"
        "\n"
        "export enum Status {\n"
        '  Pending = "PENDING",\n'
        '  Done = "DONE",\n'
        "}\n"
        "\n"
        "export const OrderCard = ({ id }: { id: string }) => {\n"
        '  return <div className="order-card">{id}</div>;\n'
        "};\n"
        "\n"
        "export const MAX_RETRIES = 3;\n",
        encoding="utf-8",
    )

    cache: dict[Path, object] = {}
    idx = si.load_file_symbols(tsx_file, cache)
    assert idx.parse_error is None
    assert idx.symbols["fetchOrder"] == [(2, 6)]
    assert idx.symbols["OrderController"] == [(8, 21)]
    assert idx.symbols["create"] == [(10, 12)]
    assert idx.symbols["OrderController.create"] == [(10, 12)]
    assert idx.symbols["count"] == [(14, 16)]
    assert idx.symbols["OrderController.count"] == [(14, 16)]
    assert idx.symbols["arrow"] == [(18, 20)]
    assert idx.symbols["OrderController.arrow"] == [(18, 20)]
    assert idx.symbols["OrderDto"] == [(23, 25)]
    assert idx.symbols["OrderId"] == [(27, 29)]
    assert idx.symbols["Status"] == [(31, 34)]
    assert idx.symbols["OrderCard"] == [(36, 38)]
    assert idx.symbols["MAX_RETRIES"] == [(40, 40)]

    compact_file = tmp_path / "compact.ts"
    compact_file.write_text(
        "@Injectable() export class CompactCtrl { async create() {} get count() { return 1; } arrow = () => {} afterArrow() {} }\n",
        encoding="utf-8",
    )
    compact_idx = si.load_file_symbols(compact_file, {})
    for sym in (
        "CompactCtrl",
        "CompactCtrl.create",
        "CompactCtrl.count",
        "CompactCtrl.arrow",
        "CompactCtrl.afterArrow",
    ):
        assert compact_idx.symbols.get(sym) == [(1, 1)], f"Missing {sym} in {compact_idx.symbols}"

    semifree_file = tmp_path / "semifree.ts"
    semifree_file.write_text(
        "export abstract class SemiFreeController {\n"
        "  private logger: Logger\n"
        "  abstract init(): void\n"
        "  async create(dto: OrderDto) {\n"
        "    return dto\n"
        "  }\n"
        "  fetchField: (id: string) => Promise<OrderDto> = async (id) => {\n"
        "    return { id }\n"
        "  }\n"
        "  run() {\n"
        "    return true\n"
        "  }\n"
        "}\n"
        "\n"
        "let currentOrder: OrderDto\n"
        "export const loadOrderById: (id: string) => Promise<OrderDto> = async (id) => {\n"
        "  return { id }\n"
        "}\n"
        "export function afterTypedArrow() {\n"
        "  return currentOrder\n"
        "}\n",
        encoding="utf-8",
    )
    sf_idx = si.load_file_symbols(semifree_file, {})
    assert sf_idx.symbols["SemiFreeController"] == [(1, 13)]
    assert sf_idx.symbols["SemiFreeController.init"] == [(3, 3)]
    assert sf_idx.symbols["SemiFreeController.create"] == [(4, 6)]
    assert sf_idx.symbols["create"] == [(4, 6)]
    assert sf_idx.symbols["SemiFreeController.fetchField"] == [(7, 9)]
    assert sf_idx.symbols["fetchField"] == [(7, 9)]
    assert sf_idx.symbols["SemiFreeController.run"] == [(10, 12)]
    assert sf_idx.symbols["loadOrderById"] == [(16, 18)]
    assert sf_idx.symbols["afterTypedArrow"] == [(19, 21)]

    generic_sf_file = tmp_path / "generic_semifree.ts"
    generic_sf_file.write_text(
        "export const identity: <T>(x: T) => T = (x) => x\n"
        "\n"
        "export class ApiClient {\n"
        "  request: <T>(url: string) => Promise<T> = async (url) => {\n"
        "    return fetch(url) as unknown as T\n"
        "  }\n"
        "  code: string\n"
        "  is(role: string): boolean {\n"
        "    return this.code === role\n"
        "  }\n"
        "  tag: string\n"
        "  extends(base: string): boolean {\n"
        "    return this.tag.startsWith(base)\n"
        "  }\n"
        "}\n"
        "\n"
        "export function createLoader(): <T>(id: string) => Promise<T> {\n"
        "  return async <T>(id: string) => {\n"
        "    return id as unknown as T\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    gsf_idx = si.load_file_symbols(generic_sf_file, {})
    assert gsf_idx.symbols.get("identity") == [(1, 1)]
    assert gsf_idx.symbols.get("ApiClient") == [(3, 15)]
    assert gsf_idx.symbols.get("request") == [(4, 6)]
    assert gsf_idx.symbols.get("ApiClient.request") == [(4, 6)]
    assert "Promise" not in gsf_idx.symbols
    assert "ApiClient.Promise" not in gsf_idx.symbols
    assert gsf_idx.symbols.get("is") == [(8, 10)]
    assert gsf_idx.symbols.get("ApiClient.is") == [(8, 10)]
    assert gsf_idx.symbols.get("extends") == [(12, 14)]
    assert gsf_idx.symbols.get("ApiClient.extends") == [(12, 14)]
    assert gsf_idx.symbols.get("createLoader") == [(17, 21)]

    cond_file = tmp_path / "cond_types.ts"
    cond_file.write_text(
        "export function firstArg<F>(fn: F): F extends ((a: infer A) => unknown) ? A : never {\n"
        "  return fn as never\n"
        "}\n"
        "\n"
        "export function unwrap<T>(val: T): T extends (string | number) ? string : number {\n"
        "  return val as never\n"
        "}\n"
        "\n"
        "export function isOrder(x: unknown): x is ({ id: string } | null) {\n"
        "  return x !== null\n"
        "}\n"
        "\n"
        "export function unwrapAsync<T>(val: T): T extends\n"
        "  Promise<infer U> ? U : T {\n"
        "  return val as never\n"
        "}\n",
        encoding="utf-8",
    )
    cond_idx = si.load_file_symbols(cond_file, {})
    assert cond_idx.symbols.get("firstArg") == [(1, 3)]
    assert cond_idx.symbols.get("unwrap") == [(5, 7)]
    assert cond_idx.symbols.get("isOrder") == [(9, 11)]
    assert cond_idx.symbols.get("unwrapAsync") == [(13, 16)]
    assert "extends" not in cond_idx.symbols
    assert "is" not in cond_idx.symbols

    spaced_method_file = tmp_path / "spaced_method.ts"
    spaced_method_file.write_text(
        "export class RoleGuard {\n"
        "  code: string\n"
        "  is (role: string): boolean {\n"
        "    return this.code === role\n"
        "  }\n"
        "}\n"
        "export class SingleLineRoleGuard { code: string is (role: string): boolean { return this.code === role } }\n",
        encoding="utf-8",
    )
    sm_idx = si.load_file_symbols(spaced_method_file, {})
    assert sm_idx.symbols.get("RoleGuard") == [(1, 6)]
    assert sm_idx.symbols.get("is") == [(3, 5), (7, 7)]
    assert sm_idx.symbols.get("RoleGuard.is") == [(3, 5)]
    assert sm_idx.symbols.get("SingleLineRoleGuard.is") == [(7, 7)]


def test_tsx_jsx_apostrophes_and_unclosed_quotes_preserve_subsequent_symbols(
    tmp_path: Path,
) -> None:
    si = _load_symbol_indexers()

    tsx_file = tmp_path / "EmptyState.tsx"
    tsx_file.write_text(
        "export const EmptyState = () => (\n"
        "  <p>You don't have orders.</p>\n"
        ");\n"
        "\n"
        "export function formatStatus() {\n"
        "  return 'created';\n"
        "}\n"
        "\n"
        "export class OrderView {\n"
        "  renderCopy(user: string) {\n"
        "    return <span>{user}'s order & <b>Bob</b>'s badge isn't ready</span>;\n"
        "  }\n"
        "\n"
        "  renderQuoted() {\n"
        "    return <div>'hi!'</div>; // don't use {\n"
        "  }\n"
        "\n"
        "  nextMethod() {\n"
        "    const cont = 'line1 \\\n"
        "line2 {';\n"
        "    return cont;\n"
        "  }\n"
        "}\n"
        "\n"
        "export const isAfterBrace = (c: string) => c>'{';\n"
        "export const BRACE = <string>'{';\n"
        "export function Msg() { return <p>Don't</p>; }\n"
        "export const AfterMsg = () => <div>OK</div>;\n",
        encoding="utf-8",
    )

    idx = si.load_file_symbols(tsx_file, {})
    assert idx.parse_error is None
    assert idx.symbols["EmptyState"] == [(1, 3)]
    assert idx.symbols["formatStatus"] == [(5, 7)]
    assert idx.symbols["OrderView"] == [(9, 23)]
    assert idx.symbols["OrderView.renderCopy"] == [(10, 12)]
    assert idx.symbols["OrderView.renderQuoted"] == [(14, 16)]
    assert idx.symbols["OrderView.nextMethod"] == [(18, 22)]
    assert idx.symbols["isAfterBrace"] == [(25, 25)]
    assert idx.symbols["BRACE"] == [(26, 26)]
    assert idx.symbols["Msg"] == [(27, 27)]
    assert idx.symbols["AfterMsg"] == [(28, 28)]


def test_go_functions_pointer_receivers_types_and_consts(tmp_path: Path) -> None:
    si = _load_symbol_indexers()

    go_file = tmp_path / "server.go"
    go_file.write_text(
        "package server\n"
        "\n"
        "type Server[T any] struct {\n"
        "\taddr string\n"
        "}\n"
        "\n"
        "type Handler interface {\n"
        "\tServe() error\n"
        "}\n"
        "\n"
        "const (\n"
        "\tMaxConn = 100\n"
        ")\n"
        "\n"
        "func NewServer(addr string) *Server[string] {\n"
        "\treturn &Server[string]{addr: addr}\n"
        "}\n"
        "\n"
        "func (s *Server[T]) Start(port int) error {\n"
        "\treturn nil\n"
        "}\n",
        encoding="utf-8",
    )

    idx = si.load_file_symbols(go_file, {})
    assert idx.parse_error is None
    assert idx.symbols["Server"] == [(3, 5)]
    assert idx.symbols["Handler"] == [(7, 9)]
    assert idx.symbols["MaxConn"] == [(12, 12)]
    assert idx.symbols["NewServer"] == [(15, 17)]
    assert idx.symbols["Start"] == [(19, 21)]
    assert idx.symbols["Server.Start"] == [(19, 21)]


def test_rust_lifetimes_nested_comments_raw_strings_and_impl_blocks(
    tmp_path: Path,
) -> None:
    si = _load_symbol_indexers()

    rs_file = tmp_path / "engine.rs"
    rs_file.write_text(
        "#[derive(Debug)]\n"
        "pub struct Engine<'a> {\n"
        "    pub name: &'a str,\n"
        "}\n"
        "\n"
        "pub enum Mode {\n"
        "    Fast,\n"
        "    Safe,\n"
        "}\n"
        "\n"
        "pub trait Runner {\n"
        "    fn is_ready(&self) -> bool;\n"
        "}\n"
        "\n"
        "pub async fn bootstrap<'a>(name: &'a str) -> Engine<'a> {\n"
        "    Engine { name }\n"
        "}\n"
        "\n"
        "impl<'a> Runner for Engine<'a> {\n"
        "    pub fn execute(&'a self) -> &'a str {\n"
        '        let s = r#"{"unbalanced"#;\n'
        "        /* outer /* inner { */ */\n"
        "        let _ = s;\n"
        '        "ok"\n'
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    idx = si.load_file_symbols(rs_file, {})
    assert idx.parse_error is None
    assert idx.symbols["Engine"] == [(1, 4)]
    assert idx.symbols["Mode"] == [(6, 9)]
    assert idx.symbols["Runner"] == [(11, 13)]
    assert idx.symbols["bootstrap"] == [(15, 17)]
    assert idx.symbols["execute"] == [(20, 25)]
    assert idx.symbols["Engine.execute"] == [(20, 25)]
    assert idx.symbols["Engine::execute"] == [(20, 25)]


def test_java_annotations_classes_records_interfaces_and_methods(
    tmp_path: Path,
) -> None:
    si = _load_symbol_indexers()

    java_file = tmp_path / "BillingResource.java"
    java_file.write_text(
        "package com.example.billing;\n"
        "\n"
        "public interface PaymentGateway {\n"
        "    boolean ping();\n"
        "}\n"
        "\n"
        "@RestController\n"
        "public class BillingResource {\n"
        "    public static final int MAX_ATTEMPTS = 5;\n"
        "\n"
        '    @PostMapping("/charge")\n'
        "    public Response chargeCard(ChargeRequest req) {\n"
        "        return new Response(true);\n"
        "    }\n"
        "}\n"
        "\n"
        "public record ChargeRequest(String cardId, int cents) {\n"
        "}\n",
        encoding="utf-8",
    )

    idx = si.load_file_symbols(java_file, {})
    assert idx.parse_error is None
    assert idx.symbols["PaymentGateway"] == [(3, 5)]
    assert idx.symbols["BillingResource"] == [(7, 15)]
    assert idx.symbols["MAX_ATTEMPTS"] == [(9, 9)]
    assert idx.symbols["BillingResource.MAX_ATTEMPTS"] == [(9, 9)]
    assert idx.symbols["chargeCard"] == [(11, 14)]
    assert idx.symbols["BillingResource.chargeCard"] == [(11, 14)]
    assert idx.symbols["ChargeRequest"] == [(17, 18)]


def test_lexer_ignores_braces_in_strings_templates_regexes_and_rust_lifetimes(
    tmp_path: Path,
) -> None:
    si = _load_symbol_indexers()

    mjs_file = tmp_path / "hazards.mjs"
    mjs_file.write_text(
        "export function sanitizeInput(raw) {\n"
        "  const pattern = /foo{1,2}\\/\\*/g;\n"
        '  const msg = `hello ${"{world}"}`;\n'
        '  return msg.replace(pattern, "");\n'
        "}\n"
        "\n"
        "export function afterJsHazards() {\n"
        "  return true;\n"
        "}\n",
        encoding="utf-8",
    )
    mjs_idx = si.load_file_symbols(mjs_file, {})
    assert mjs_idx.symbols["sanitizeInput"] == [(1, 5)]
    assert mjs_idx.symbols["afterJsHazards"] == [(7, 9)]

    go_file = tmp_path / "hazards.go"
    go_file.write_text(
        "package main\n"
        "\n"
        "func rawBrace() string {\n"
        "\treturn `{`\n"
        "}\n"
        "\n"
        "func AfterGoHazard() int {\n"
        "\treturn 42\n"
        "}\n",
        encoding="utf-8",
    )
    go_idx = si.load_file_symbols(go_file, {})
    assert go_idx.symbols["rawBrace"] == [(3, 5)]
    assert go_idx.symbols["AfterGoHazard"] == [(7, 9)]

    java_file = tmp_path / "Hazards.java"
    java_file.write_text(
        "public class Hazards {\n"
        "    public String textBlock() {\n"
        '        return """\n'
        "{\n"
        '""";\n'
        "    }\n"
        "\n"
        "    public int afterJavaHazard() {\n"
        "        return 7;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    java_idx = si.load_file_symbols(java_file, {})
    assert java_idx.symbols["Hazards.textBlock"] == [(2, 6)]
    assert java_idx.symbols["Hazards.afterJavaHazard"] == [(8, 10)]

    rs_file = tmp_path / "hazards.rs"
    rs_file.write_text(
        "pub fn lifetime_and_char<'a>(input: &'a str) -> char {\n"
        "    let brace = '{';\n"
        "    let _ = input;\n"
        "    brace\n"
        "}\n"
        "\n"
        "pub fn after_rust_hazard<'a>(x: &'a str) -> &'a str {\n"
        "    x\n"
        "}\n",
        encoding="utf-8",
    )
    rs_idx = si.load_file_symbols(rs_file, {})
    assert rs_idx.symbols["lifetime_and_char"] == [(1, 5)]
    assert rs_idx.symbols["after_rust_hazard"] == [(7, 9)]


def test_validator_enforces_multilang_explicit_and_implicit_symbol_drift_and_intra_wiki_exclusion(
    tmp_path: Path,
) -> None:
    si = _load_symbol_indexers()
    validator = _load_validator()

    # Backward-compatibility aliases required by v0.1.0 contract
    assert validator._PythonSymbolIndex is si.SymbolIndex
    assert validator._load_python_symbols is si.load_file_symbols

    (tmp_path / "handbook").mkdir(parents=True)
    (tmp_path / "web").mkdir(parents=True)
    (tmp_path / "svc").mkdir(parents=True)
    (tmp_path / "engine").mkdir(parents=True)
    (tmp_path / "billing").mkdir(parents=True)

    tsx_src = tmp_path / "web" / "OrderCard.tsx"
    tsx_src.write_text(
        "export const OrderCard = ({ id }: { id: string }) => {\n"
        "  return <div>{id}</div>;\n"
        "};\n",
        encoding="utf-8",
    )
    go_src = tmp_path / "svc" / "server.go"
    go_src.write_text(
        "package svc\n\n"
        "type Server struct{}\n\n"
        "func (s *Server) Start() error {\n"
        "\treturn nil\n"
        "}\n",
        encoding="utf-8",
    )
    rs_src = tmp_path / "engine" / "lib.rs"
    rs_src.write_text(
        "pub struct Engine;\n\n"
        "impl Engine {\n"
        "    pub fn execute(&self) -> bool {\n"
        "        true\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    java_src = tmp_path / "billing" / "BillingResource.java"
    java_src.write_text(
        "public class BillingResource {\n"
        "    public boolean chargeCard() {\n"
        "        return true;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    readme_md = tmp_path / "README.md"
    readme_md.write_text("# Demo Polyglot Repo\n", encoding="utf-8")

    pipeline_md = tmp_path / "handbook" / "01-pipeline.md"
    pipeline_md.write_text(
        "# Flow 01\n\n"
        "> **Code Wiki Baseline**: commit `0000000` (Updated: `2026-12-30`)\n\n"
        "```mermaid\nflowchart LR\n  A --> B\n```\n",
        encoding="utf-8",
    )

    arch_md = tmp_path / "handbook" / "architecture.md"
    arch_md.write_text(
        "# Architecture\n\n"
        "> **Code Wiki Baseline**: commit `0000000` (Updated: `2026-12-30`)\n\n"
        "```mermaid\nflowchart LR\n  Web --> Svc --> Engine --> Billing\n```\n\n"
        "- Intra-wiki flow: [Flow 01](./01-pipeline.md)\n"
        "- Intra-wiki readme: [README](../README.md)\n"
        '- TSX explicit: [OrderCard.tsx](../web/OrderCard.tsx#L1-L3 "symbol:OrderCard")\n'
        "- Go implicit backtick: [server.go](../svc/server.go#L5-L7) invokes `Server.Start`\n"
        "- Rust implicit label: [`Engine::execute`](../engine/lib.rs#L4-L6)\n"
        '- Java explicit: [BillingResource.java](../billing/BillingResource.java#L2-L4 "symbol:BillingResource.chargeCard")\n',
        encoding="utf-8",
    )

    codemap_json = tmp_path / "handbook" / "codemap.json"
    codemap_json.write_text(
        json.dumps(
            {
                "title": "Polyglot Trace",
                "traces": [
                    {
                        "id": 1,
                        "locations": [
                            {
                                "id": "1a",
                                "path": "web/OrderCard.tsx",
                                "lineNumber": 1,
                                "symbol": "OrderCard",
                            },
                            {
                                "id": "1b",
                                "path": "svc/server.go",
                                "lineNumber": 5,
                                "symbol": "Server.Start",
                            },
                            {
                                "id": "1c",
                                "path": "engine/lib.rs",
                                "lineNumber": 4,
                                "symbol": "Engine::execute",
                            },
                            {
                                "id": "1d",
                                "path": "billing/BillingResource.java",
                                "lineNumber": 2,
                                "symbol": "BillingResource.chargeCard",
                            },
                        ],
                    }
                ],
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    (tmp_path / ".code-wiki.json").write_text(
        json.dumps(
            {
                "core_pages": ["handbook/architecture.md", "handbook/01-pipeline.md"],
                "support_files": ["handbook/codemap.json", "README.md"],
            }
        ),
        encoding="utf-8",
    )

    subprocess.run(["git", "init"], cwd=tmp_path, check=True, capture_output=True)
    subprocess.run(["git", "config", "user.email", "ci@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "CI"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=tmp_path, check=True, capture_output=True)
    sha = subprocess.check_output(
        ["git", "rev-parse", "--short", "HEAD"], cwd=tmp_path, text=True
    ).strip()

    for md in (arch_md, pipeline_md):
        md.write_text(md.read_text(encoding="utf-8").replace("0000000", sha), encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(
        ["git", "commit", "-m", "pin baseline"], cwd=tmp_path, check=True, capture_output=True
    )

    # 1. Valid multi-language symbols pass both via API and Any-CWD CLI execution
    assert validator.verify_paths_detailed(tmp_path, skip_git_check=False) == ([], [])
    cli_res = subprocess.run(
        [sys.executable, str(VALIDATOR_PATH), "--root", str(tmp_path)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli_res.returncode == 0, cli_res.stdout + cli_res.stderr

    # 2. Editing intra-wiki managed .md targets (outside docs/) MUST NOT trigger source-drift
    pipeline_md.write_text(
        pipeline_md.read_text(encoding="utf-8") + "\nUpdated prose in sibling flow.\n",
        encoding="utf-8",
    )
    readme_md.write_text("# Demo Polyglot Repo\n\nExtra section.\n", encoding="utf-8")
    violations, drifts = validator.verify_paths_detailed(tmp_path, skip_git_check=False)
    assert violations == []
    assert drifts == []

    # 3. Prepending lines above symbols triggers ast-symbol-drift across Markdown + Codemap
    pad = "// pad\n" * 15
    for src in (tsx_src, go_src, rs_src, java_src):
        src.write_text(pad + src.read_text(encoding="utf-8"), encoding="utf-8")

    drift_violations = validator.verify_paths(tmp_path, skip_git_check=True)
    arch_drifts = [
        v for v in drift_violations if v.path == "handbook/architecture.md" and v.rule == "ast-symbol-drift"
    ]
    cm_drifts = [
        v for v in drift_violations if v.path == "handbook/codemap.json" and v.rule == "ast-symbol-drift"
    ]
    assert len(arch_drifts) == 4, f"Expected 4 markdown symbol drifts, got: {arch_drifts}"
    assert len(cm_drifts) == 4, f"Expected 4 codemap symbol drifts, got: {cm_drifts}"

    # 4. NUL bytes in .ts fail closed with ast-parse
    broken_ts = tmp_path / "web" / "broken.ts"
    broken_ts.write_bytes(b"export const X = 1;\x00\n")
    readme_md.write_text(
        "# Demo\n\n- Broken TS: [broken.ts](./web/broken.ts#L1)\n",
        encoding="utf-8",
    )
    nul_violations = validator.verify_paths(tmp_path, [readme_md], skip_git_check=True)
    assert [v.rule for v in nul_violations] == ["ast-parse"]


def test_spec_5_2_constructors_namespaces_react_wrappers_go_vars_and_rust_escaped_quote(
    tmp_path: Path,
) -> None:
    si = _load_symbol_indexers()

    # 1. TS/TSX constructors, namespaces/modules, and (React.)?(memo|forwardRef)
    tsx_file = tmp_path / "spec52.tsx"
    tsx_file.write_text(
        "export class PaymentClient {\n"
        "  @Inject()\n"
        "  constructor(private readonly apiKey: string) {\n"
        "    void this.apiKey;\n"
        "  }\n"
        "}\n"
        "\n"
        "export namespace Billing {\n"
        "  export function formatInvoice(cents: number): string {\n"
        "    return String(cents);\n"
        "  }\n"
        "  export class InvoiceStore {\n"
        "    constructor() {}\n"
        "    save(): boolean {\n"
        "      return true;\n"
        "    }\n"
        "  }\n"
        "  export interface LineItem {\n"
        "    sku: string;\n"
        "  }\n"
        "  export type Cents = number;\n"
        "  export enum TaxKind {\n"
        "    Vat = 1,\n"
        "  }\n"
        "  export const TAX_RATE = 20;\n"
        "}\n"
        "\n"
        "module LegacyBilling {\n"
        "  export function migrate(): boolean {\n"
        "    return true;\n"
        "  }\n"
        "}\n"
        "\n"
        "export const renderMemoRow = memo(({ label }: { label: string }) => <div>{label}</div>);\n"
        "export const renderTypedMemo = React.memo<{ id: string }>(({ id }) => {\n"
        "  return <span>{id}</span>;\n"
        "});\n"
        "export const focusableField = forwardRef((props: { name: string }, _ref: unknown) => (\n"
        "  <input name={props.name} />\n"
        "));\n"
        "export const typedForwardField = React.forwardRef<\n"
        "  HTMLInputElement,\n"
        "  { label: string }\n"
        ">((props, _ref) => {\n"
        "  return <input aria-label={props.label} />;\n"
        "});\n",
        encoding="utf-8",
    )
    tsx_idx = si.load_file_symbols(tsx_file, {})
    assert tsx_idx.parse_error is None
    assert tsx_idx.symbols.get("PaymentClient") == [(1, 6)]
    assert tsx_idx.symbols.get("PaymentClient.constructor") == [(2, 5)]
    assert (2, 5) in tsx_idx.symbols.get("constructor", [])
    assert tsx_idx.symbols.get("Billing") == [(8, 26)]
    assert tsx_idx.symbols.get("formatInvoice") == [(9, 11)]
    assert tsx_idx.symbols.get("Billing.formatInvoice") == [(9, 11)]
    assert tsx_idx.symbols.get("InvoiceStore") == [(12, 17)]
    assert tsx_idx.symbols.get("Billing.InvoiceStore") == [(12, 17)]
    assert tsx_idx.symbols.get("InvoiceStore.constructor") == [(13, 13)]
    assert tsx_idx.symbols.get("Billing.InvoiceStore.constructor") == [(13, 13)]
    assert tsx_idx.symbols.get("InvoiceStore.save") == [(14, 16)]
    assert tsx_idx.symbols.get("Billing.InvoiceStore.save") == [(14, 16)]
    assert tsx_idx.symbols.get("LineItem") == [(18, 20)]
    assert tsx_idx.symbols.get("Billing.LineItem") == [(18, 20)]
    assert tsx_idx.symbols.get("Cents") == [(21, 21)]
    assert tsx_idx.symbols.get("Billing.Cents") == [(21, 21)]
    assert tsx_idx.symbols.get("TaxKind") == [(22, 24)]
    assert tsx_idx.symbols.get("Billing.TaxKind") == [(22, 24)]
    assert tsx_idx.symbols.get("TAX_RATE") == [(25, 25)]
    assert tsx_idx.symbols.get("Billing.TAX_RATE") == [(25, 25)]
    assert tsx_idx.symbols.get("LegacyBilling") == [(28, 32)]
    assert tsx_idx.symbols.get("migrate") == [(29, 31)]
    assert tsx_idx.symbols.get("LegacyBilling.migrate") == [(29, 31)]
    assert tsx_idx.symbols.get("renderMemoRow") == [(34, 34)]
    assert tsx_idx.symbols.get("renderTypedMemo") == [(35, 37)]
    assert tsx_idx.symbols.get("focusableField") == [(38, 40)]
    assert tsx_idx.symbols.get("typedForwardField") == [(41, 46)]

    cjs_file = tmp_path / "legacy.cjs"
    cjs_file.write_text(
        "module.exports = { ok: true };\n"
        "function afterCommonJsExports() {\n"
        "  return 1;\n"
        "}\n",
        encoding="utf-8",
    )
    cjs_idx = si.load_file_symbols(cjs_file, {})
    assert cjs_idx.symbols.get("afterCommonJsExports") == [(2, 4)]

    # 2. Go top-level single and grouped `var`
    go_file = tmp_path / "vars.go"
    go_file.write_text(
        "package config\n"
        "\n"
        "var DefaultTimeout = 30\n"
        "var ErrRead, ErrWrite = 1, 2\n"
        "\n"
        "var (\n"
        "\tGlobalPort = 8080\n"
        "\tGlobalHost string\n"
        ")\n",
        encoding="utf-8",
    )
    go_idx = si.load_file_symbols(go_file, {})
    assert go_idx.symbols.get("DefaultTimeout") == [(3, 3)]
    assert go_idx.symbols.get("ErrRead") == [(4, 4)]
    assert go_idx.symbols.get("ErrWrite") == [(4, 4)]
    assert go_idx.symbols.get("GlobalPort") == [(7, 7)]
    assert go_idx.symbols.get("GlobalHost") == [(8, 8)]

    # 3. Java constructors (annotated class constructor & compact record constructor)
    java_file = tmp_path / "LedgerService.java"
    java_file.write_text(
        "package com.example.ledger;\n"
        "\n"
        "public class LedgerService {\n"
        "    private final String url;\n"
        "\n"
        "    @Autowired\n"
        "    public LedgerService(String url) {\n"
        "        this.url = url;\n"
        "    }\n"
        "\n"
        "    public String endpoint() {\n"
        "        return this.url;\n"
        "    }\n"
        "}\n"
        "\n"
        "public record LedgerEntry(String id) {\n"
        "    public LedgerEntry {\n"
        "        if (id == null) {\n"
        "            throw new IllegalArgumentException();\n"
        "        }\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    java_idx = si.load_file_symbols(java_file, {})
    assert java_idx.symbols.get("LedgerService.LedgerService") == [(6, 9)]
    assert java_idx.symbols.get("LedgerService") == [(3, 14), (6, 9)]
    assert java_idx.symbols.get("LedgerService.endpoint") == [(11, 13)]
    assert java_idx.symbols.get("LedgerEntry.LedgerEntry") == [(17, 21)]
    assert java_idx.symbols.get("LedgerEntry") == [(16, 22), (17, 21)]

    # 4. Rust escaped single-quote char literal `'\''` consumes its closing quote
    assert si._try_scan_rust_char_literal("'\\''", 0) == 4
    rs_file = tmp_path / "escaped_quote.rs"
    rs_file.write_text(
        "pub fn is_quote_or_brace(ch: char) -> bool {\n"
        "    matches!(ch, '\\''|'{')\n"
        "}\n"
        "\n"
        "pub fn after_escaped_quote() -> i32 {\n"
        "    42\n"
        "}\n",
        encoding="utf-8",
    )
    rs_idx = si.load_file_symbols(rs_file, {})
    assert rs_idx.symbols.get("is_quote_or_brace") == [(1, 3)]
    assert rs_idx.symbols.get("after_escaped_quote") == [(5, 7)]


def test_ts_comparison_initializers_never_swallow_subsequent_declarations(
    tmp_path: Path,
) -> None:
    si = _load_symbol_indexers()

    # 1. Statement-separated `<` comparison followed later by `> (...)` + comma-separated `A = x < 1, B = y > (2);`
    cmp_ts = tmp_path / "comparisons.ts"
    cmp_ts.write_text(
        "const isSmall = a < b;\n"
        "export function mustSurvive() {\n"
        "  return 1;\n"
        "}\n"
        "const isAbove = c > (minVal);\n"
        "export const A = x < 1,\n"
        "  B = y > (2);\n"
        "export const notMemo = React.memo < limitVal;\n"
        "export function afterNotMemo() {\n"
        "  return 2;\n"
        "}\n",
        encoding="utf-8",
    )
    cmp_idx = si.load_file_symbols(cmp_ts, {})
    assert cmp_idx.symbols.get("mustSurvive") == [(2, 4)]
    assert cmp_idx.symbols.get("A") == [(6, 6)]
    assert cmp_idx.symbols.get("B") == [(7, 7)]
    assert "notMemo" not in cmp_idx.symbols
    assert cmp_idx.symbols.get("afterNotMemo") == [(9, 11)]

    # 2. `semi: false` classes with `<` comparisons before methods and later `> (...)` fields
    semi_cls_ts = tmp_path / "semi_class_cmp.ts"
    semi_cls_ts.write_text(
        "export class ThresholdChecker {\n"
        "  isSmall = () => this.a < this.b\n"
        "  createOrder() {\n"
        "    return 1\n"
        "  }\n"
        "  isAbove = () => this.c > (this.minVal)\n"
        "}\n"
        "\n"
        "export class PlainFieldChecker {\n"
        "  private isSmall = this.a < this.b\n"
        "  createOrder() {\n"
        "    return 1\n"
        "  }\n"
        "  private isAbove = this.c > (this.minVal)\n"
        "}\n",
        encoding="utf-8",
    )
    sc_idx = si.load_file_symbols(semi_cls_ts, {})
    assert sc_idx.symbols.get("ThresholdChecker") == [(1, 7)]
    assert sc_idx.symbols.get("ThresholdChecker.isSmall") == [(2, 2)]
    assert sc_idx.symbols.get("ThresholdChecker.createOrder") == [(3, 5)]
    assert sc_idx.symbols.get("ThresholdChecker.isAbove") == [(6, 6)]
    assert sc_idx.symbols.get("PlainFieldChecker") == [(9, 15)]
    assert sc_idx.symbols.get("PlainFieldChecker.createOrder") == [(11, 13)]

    # 3. `semi: false` TSX: JSX on next line does NOT continue prior initializer, while multi-line `memo\n<Props>(...)` works
    semi_tsx = tmp_path / "semi_jsx_and_generic_call.tsx"
    semi_tsx.write_text(
        'export const TitleText = "hi"\n'
        "<div>Hello</div>\n"
        "export const View = () => <div>Hello</div>\n"
        "export const SelfClosingView = () => <input disabled />\n"
        "export const MemoView = React.memo\n"
        "  <ViewProps>((p) => (\n"
        "    <div>{p.name}</div>\n"
        "  ))\n"
        "export const NestedGenericMemo = memo<Readonly<Map<string, Array<ViewProps>>>>((p) => (\n"
        "  <div>{String(Boolean(p))}</div>\n"
        "))\n",
        encoding="utf-8",
    )
    stx_idx = si.load_file_symbols(semi_tsx, {})
    assert stx_idx.symbols.get("TitleText") == [(1, 1)]
    assert stx_idx.symbols.get("View") == [(3, 3)]
    assert stx_idx.symbols.get("SelfClosingView") == [(4, 4)]
    assert stx_idx.symbols.get("MemoView") == [(5, 8)]
    assert stx_idx.symbols.get("NestedGenericMemo") == [(9, 11)]


