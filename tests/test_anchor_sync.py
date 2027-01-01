#!/usr/bin/env python3
"""Unit and CLI tests for Code Wiki v0.3.0 `#L` anchor & Codemap auto-sync engine."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "code-wiki" / "scripts"
ANCHOR_SYNC_PATH = SCRIPTS_DIR / "anchor_sync.py"
VALIDATOR_PATH = SCRIPTS_DIR / "verify_code_wiki_links.py"


def _load_script_module(module_name: str, script_path: Path):
    assert script_path.is_file(), f"Missing script: {script_path}"
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_sync_and_verify():
    verify_mod = _load_script_module("verify_code_wiki_links", VALIDATOR_PATH)
    sync_mod = _load_script_module("anchor_sync", ANCHOR_SYNC_PATH)
    return sync_mod, verify_mod


def _run_cli_captured(sync_mod, argv: list[str]) -> tuple[int, str, str]:
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    with contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
        code = sync_mod.run_sync_cli(argv)
    return code, out_buf.getvalue(), err_buf.getvalue()


def test_explicit_symbols_multilang_dry_run_check_write_and_baseline_preservation(
    tmp_path: Path,
) -> None:
    sync_mod, verify_mod = _load_sync_and_verify()

    (tmp_path / "docs" / "flows" / "diagrams").mkdir(parents=True)
    (tmp_path / "src" / "orders").mkdir(parents=True)
    (tmp_path / "src" / "payments").mkdir(parents=True)
    (tmp_path / "web" / "app").mkdir(parents=True)
    (tmp_path / "cmd" / "gateway").mkdir(parents=True)
    (tmp_path / "crates" / "limiter").mkdir(parents=True)
    (tmp_path / "java" / "billing").mkdir(parents=True)

    py_file = tmp_path / "src" / "orders" / "service.py"
    ts_file = tmp_path / "src" / "payments" / "gateway.ts"
    tsx_file = tmp_path / "web" / "app" / "AuthView.tsx"
    go_file = tmp_path / "cmd" / "gateway" / "server.go"
    rs_file = tmp_path / "crates" / "limiter" / "bucket.rs"
    java_file = tmp_path / "java" / "billing" / "InvoiceProcessor.java"

    # Write shifted source files (old doc anchors no longer match; ts_file also shrank below old #L80-L90)
    pad_py = "\n".join(f"# header line {i}" for i in range(1, 15))
    py_file.write_text(
        f"{pad_py}\n"
        "MAX_BATCH_SIZE = 100\n\n"
        "class OrderService:\n"
        "    def create_order(self, sku: str) -> dict[str, str]:\n"
        "        return {'sku': sku}\n",
        encoding="utf-8",
    )
    ts_file.write_text(
        "// payment module\n"
        "// shifted down\n"
        "export class PaymentGateway {\n"
        "  async authorize(cents: number): Promise<boolean> {\n"
        "    return cents > 0;\n"
        "  }\n"
        "}\n",
        encoding="utf-8",
    )
    tsx_file.write_text(
        "import React from 'react';\n\n"
        "// shifted component\n"
        "export function AuthView(): JSX.Element {\n"
        "  return <main>Sign In</main>;\n"
        "}\n",
        encoding="utf-8",
    )
    go_file.write_text(
        "package main\n\n"
        "// gateway server\n"
        "type GatewayServer struct {\n"
        "\tPort int\n"
        "}\n\n"
        "func (g *GatewayServer) Start() error {\n"
        "\treturn nil\n"
        "}\n",
        encoding="utf-8",
    )
    rs_file.write_text(
        "// token bucket\n"
        "// rate limiter\n"
        "pub struct TokenBucket {\n"
        "    capacity: usize,\n"
        "}\n\n"
        "impl TokenBucket {\n"
        "    pub fn acquire(&mut self, count: usize) -> bool {\n"
        "        self.capacity >= count\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    java_file.write_text(
        "package billing;\n\n"
        "// settlement engine\n"
        "public class InvoiceProcessor {\n"
        "    public static final int DEFAULT_TIMEOUT_MS = 5000;\n\n"
        "    public boolean settle(String invoiceId) {\n"
        "        return invoiceId != null && !invoiceId.isEmpty();\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )

    mmd_file = tmp_path / "docs" / "flows" / "diagrams" / "01-checkout.mmd"
    mmd_original = "flowchart LR\n  Client --> GatewayServer\n"
    mmd_file.write_text(mmd_original, encoding="utf-8")

    en_baseline = (
        "> **Code Wiki Baseline**: Verified against commit `a1b2c3d` (Updated: `2026-12-29`)."
    )
    zh_baseline = (
        "> **Code Wiki 基线**：基于提交 `f0e1d2c`（更新日期：`2026-12-29`）核验生成。"
    )

    arch_md = tmp_path / "docs" / "architecture.md"
    arch_md.write_text(
        f"# Platform Architecture\n\n{en_baseline}\n\n"
        "```mermaid\nflowchart TD\n  AuthView --> OrderService\n```\n\n"
        '- Python single: [service.py](../src/orders/service.py#L2-L4 "symbol:OrderService.create_order")\n'
        '- Python multi: [batch+create](../src/orders/service.py#L1-L4 "symbols:MAX_BATCH_SIZE, OrderService.create_order")\n'
        '- Python single-line const: [const](../src/orders/service.py#L1 "symbol:MAX_BATCH_SIZE")\n'
        '- Shrunk TS file: [gateway.ts](../src/payments/gateway.ts#L80-L90 "symbol:PaymentGateway.authorize")\n',
        encoding="utf-8",
    )

    flow_md = tmp_path / "docs" / "flows" / "01-checkout.md"
    flow_md.write_text(
        f"# Flow 01: Checkout\n\n{zh_baseline}\n\n"
        "```mermaid\nsequenceDiagram\n  AuthView->>GatewayServer: POST /checkout\n```\n\n"
        '- TSX view: [AuthView.tsx](../../web/app/AuthView.tsx#L1-L2 "symbol:AuthView")\n'
        '- Go server: [server.go](../../cmd/gateway/server.go#L2-L4 "symbol:GatewayServer.Start")\n'
        '- Rust limiter: [bucket.rs](../../crates/limiter/bucket.rs#L1-L3 "symbol:TokenBucket::acquire")\n'
        '- Java constant: [timeout](../../java/billing/InvoiceProcessor.java#L1-L2 "symbol:InvoiceProcessor.DEFAULT_TIMEOUT_MS")\n'
        '- Java method: [settle](../../java/billing/InvoiceProcessor.java#L2-L4 "symbol:InvoiceProcessor.settle")\n',
        encoding="utf-8",
    )

    # Pre-sync verification fails due to drifted/out-of-bounds #L spans
    initial_violations = verify_mod.verify_paths(tmp_path, skip_git_check=True)
    assert len(initial_violations) >= 8

    arch_before = arch_md.read_text(encoding="utf-8")
    flow_before = flow_md.read_text(encoding="utf-8")

    # 1. Dry-run leaves disk untouched and exits 0
    dry_report = sync_mod.sync_anchors(tmp_path, write=False)
    assert dry_report.wrote is False
    assert len(dry_report.updates) == 9
    assert len(dry_report.skips) == 0
    assert set(dry_report.modified_files) == {
        "docs/architecture.md",
        "docs/flows/01-checkout.md",
    }
    assert arch_md.read_text(encoding="utf-8") == arch_before
    assert flow_md.read_text(encoding="utf-8") == flow_before
    assert mmd_file.read_text(encoding="utf-8") == mmd_original

    # 2. --check exits 1 when updates are pending and does not touch files
    chk_code, _, _ = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--check"]
    )
    assert chk_code == 1
    assert arch_md.read_text(encoding="utf-8") == arch_before

    # 3. --write calibrates all #L anchors in place while preserving baselines & .mmd
    write_code, write_out, write_err = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--write"]
    )
    assert write_code == 0, write_out + write_err
    assert mmd_file.read_text(encoding="utf-8") == mmd_original

    arch_after = arch_md.read_text(encoding="utf-8")
    flow_after = flow_md.read_text(encoding="utf-8")
    assert en_baseline in arch_after
    assert zh_baseline in flow_after
    assert '#L18-L19 "symbol:OrderService.create_order"' in arch_after
    assert '#L15-L19 "symbols:MAX_BATCH_SIZE, OrderService.create_order"' in arch_after
    assert '#L15 "symbol:MAX_BATCH_SIZE"' in arch_after
    assert '#L4-L6 "symbol:PaymentGateway.authorize"' in arch_after
    assert '#L4-L6 "symbol:AuthView"' in flow_after
    assert '#L8-L10 "symbol:GatewayServer.Start"' in flow_after
    assert '#L8-L10 "symbol:TokenBucket::acquire"' in flow_after
    assert '#L5 "symbol:InvoiceProcessor.DEFAULT_TIMEOUT_MS"' in flow_after
    assert '#L7-L9 "symbol:InvoiceProcessor.settle"' in flow_after

    # 4. verify_paths now passes with 0 violations, and --check now exits 0
    assert verify_mod.verify_paths(tmp_path, skip_git_check=True) == []
    chk_after_code, _, _ = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--check"]
    )
    assert chk_after_code == 0


def test_same_line_multiple_links_inline_code_fences_and_angle_brackets(
    tmp_path: Path,
) -> None:
    sync_mod, verify_mod = _load_sync_and_verify()

    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "src").mkdir(parents=True)
    route_dir = tmp_path / "web" / "app" / "(auth)" / "[id]"
    route_dir.mkdir(parents=True)

    (tmp_path / "src" / "svc.py").write_text(
        "# line 1\n"
        "# line 2\n"
        "# line 3\n"
        "class OrderService:\n"
        "    def create(self) -> bool:\n"
        "        return True\n\n"
        "    def cancel(self) -> bool:\n"
        "        return False\n",
        encoding="utf-8",
    )
    (route_dir / "page.tsx").write_text(
        "// route group page\n"
        "// line 2\n"
        "// line 3\n"
        "// line 4\n"
        "export default function AuthPage() {\n"
        "  return <div>Auth</div>;\n"
        "}\n",
        encoding="utf-8",
    )

    inline_pseudo_1 = '`[a](svc.py#L1-L2 "symbol:OrderService.create")`'
    inline_pseudo_2 = '`` `[b](../src/svc.py#L1-L2 "symbol:OrderService.cancel")` ``'
    fenced_block = (
        "```markdown\n"
        '- Example untouched: [create](../src/svc.py#L1-L2 "symbol:OrderService.create")\n'
        "```\n\n"
        "~~~\n"
        '- Tilde fence untouched: [cancel](../src/svc.py#L1-L2 "symbol:OrderService.cancel")\n'
        "~~~"
    )

    arch_md = tmp_path / "docs" / "architecture.md"
    arch_md.write_text(
        "# Architecture\n\n"
        "> **Code Wiki Baseline**: commit `998877a` (Updated: `2026-12-30`)\n\n"
        "```mermaid\ngraph LR\n  AuthPage --> OrderService\n```\n\n"
        f"{fenced_block}\n\n"
        f"- Multi-link line: {inline_pseudo_1} then "
        '[create](../src/svc.py#L1-L2 "symbol:OrderService.create") and '
        f"{inline_pseudo_2} plus "
        "[angle](<../web/app/(auth)/[id]/page.tsx#L1-L3> 'symbol:AuthPage') and "
        '[encoded](../web/app/%28auth%29/%5Bid%5D/page.tsx#L1-L2 "symbol:AuthPage") and '
        '[cancel](../src/svc.py#L1-L2 "symbol:OrderService.cancel")!\n',
        encoding="utf-8",
    )

    report = sync_mod.sync_anchors(tmp_path, write=True)
    assert report.wrote is True
    assert len(report.updates) == 4
    assert len(report.skips) == 0

    updated_text = arch_md.read_text(encoding="utf-8")
    assert inline_pseudo_1 in updated_text
    assert inline_pseudo_2 in updated_text
    assert f"{fenced_block}\n" in updated_text
    assert '[create](../src/svc.py#L5-L6 "symbol:OrderService.create")' in updated_text
    assert "[angle](<../web/app/(auth)/[id]/page.tsx#L5-L7> 'symbol:AuthPage')" in updated_text
    assert '[encoded](../web/app/%28auth%29/%5Bid%5D/page.tsx#L5-L7 "symbol:AuthPage")' in updated_text
    assert '[cancel](../src/svc.py#L8-L9 "symbol:OrderService.cancel")!' in updated_text

    assert verify_mod.verify_paths(tmp_path, skip_git_check=True) == []


def test_implicit_label_drift_and_list_context_subbullet_expansion(
    tmp_path: Path,
) -> None:
    sync_mod, verify_mod = _load_sync_and_verify()

    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "src").mkdir(parents=True)

    # 1. useSocket.ts: batchAlerts at L10-L18, useSocketHook at L20-L40
    socket_lines: list[str] = [f"// header {i}" for i in range(1, 10)]
    socket_lines.append("function batchAlerts(queue: string[]): string[] {")
    for i in range(11, 18):
        socket_lines.append(f"  // batch step {i}")
    socket_lines.append("  return queue;\n}" if False else "}")
    # Ensure exact 1-based lines: L10..L18 for batchAlerts, L19 blank, L20..L40 for useSocketHook
    socket_lines = [f"// header {i}" for i in range(1, 10)]  # L1-L9 (9 lines)
    socket_lines.append("function batchAlerts(items: string[]): string[] {")  # L10
    for i in range(11, 17):
        socket_lines.append(f"  // batch logic {i}")  # L11-L16
    socket_lines.append("  return items;")  # L17
    socket_lines.append("}")  # L18
    socket_lines.append("")  # L19
    socket_lines.append("export function useSocketHook(url: string): void {")  # L20
    for i in range(21, 40):
        socket_lines.append(f"  // hook lifecycle {i}")  # L21-L39
    socket_lines.append("}")  # L40
    assert len(socket_lines) == 40
    (tmp_path / "src" / "useSocket.ts").write_text(
        "\n".join(socket_lines) + "\n", encoding="utf-8"
    )

    # 2. gateway.ts for Mode 2 implicit [label] tests
    (tmp_path / "src" / "gateway.ts").write_text(
        "// line 1\n"
        "// line 2\n"
        "// line 3\n"
        "// line 4\n"
        "// line 5\n"
        "// line 6\n"
        "export class PaymentGateway {\n"
        "  capture(orderId: string): boolean {\n"
        "    return Boolean(orderId);\n"
        "  }\n"
        "}\n\n"
        "export function captureOrder(orderId: string): boolean {\n"
        "  return new PaymentGateway().capture(orderId);\n"
        "}\n",
        encoding="utf-8",
    )

    # 3. worker.py for Mode 3 full-drift shift + table cell context
    (tmp_path / "src" / "worker.py").write_text(
        "# worker module\n"
        "# line 2\n"
        "# line 3\n"
        "# line 4\n"
        "# line 5\n"
        "# line 6\n"
        "# line 7\n"
        "# line 8\n"
        "# line 9\n"
        "def run_dispatch_loop() -> int:\n"
        "    total = 0\n"
        "    return total\n",
        encoding="utf-8",
    )

    guide_md = tmp_path / "docs" / "guide.md"
    guide_md.write_text(
        "# Component Guide\n\n"
        "- Mode 2 backtick label drifted: [`PaymentGateway.capture`](../src/gateway.ts#L1-L3)\n"
        "- Mode 2 call-suffix label drifted: [captureOrder()](../src/gateway.ts#L1-L2)\n"
        "- Mode 2 already overlapping class (keep untouched): [PaymentGateway](../src/gateway.ts#L7-L9)\n"
        "- Mode 3 sub-bullet expansion: [useSocket.ts](../src/useSocket.ts#L20-L40)\n"
        "  - Coalesces burst events via `batchAlerts`\n"
        "- Mode 3 already-valid multi-symbol mention (keep untouched): [useSocket.ts](../src/useSocket.ts#L20-L40)\n"
        "  - Runs `useSocketHook` and delegates queuing to `batchAlerts`\n"
        "- Mode 3 full-drift shift (no symbol at L1-L3): [worker.py](../src/worker.py#L1-L3)\n"
        "  - Entry loop `run_dispatch_loop`\n\n"
        "| Component | Entry |\n"
        "| --- | --- |\n"
        "| Worker | [worker.py](../src/worker.py#L2-L4) calls `run_dispatch_loop` |\n",
        encoding="utf-8",
    )
    (tmp_path / ".code-wiki.json").write_text(
        json.dumps({"support_files": ["docs/guide.md"]}), encoding="utf-8"
    )

    assert len(verify_mod.verify_paths(tmp_path, skip_git_check=True)) >= 4

    report = sync_mod.sync_anchors(tmp_path, write=True)
    assert report.wrote is True
    assert len(report.skips) == 0
    assert len(report.updates) == 5

    after = guide_md.read_text(encoding="utf-8")
    assert "[`PaymentGateway.capture`](../src/gateway.ts#L8-L10)" in after
    assert "[captureOrder()](../src/gateway.ts#L13-L15)" in after
    # Already-overlapping links must NOT be rewritten
    assert "keep untouched): [PaymentGateway](../src/gateway.ts#L7-L9)" in after
    assert "keep untouched): [useSocket.ts](../src/useSocket.ts#L20-L40)" in after
    # Sub-bullet expansion preserves parent L20-L40 alongside sub-bullet L10-L18 -> #L10-L40
    assert "Mode 3 sub-bullet expansion: [useSocket.ts](../src/useSocket.ts#L10-L40)" in after
    # Full drift shifts directly to L10-L12
    assert "Mode 3 full-drift shift (no symbol at L1-L3): [worker.py](../src/worker.py#L10-L12)" in after
    assert "| Worker | [worker.py](../src/worker.py#L10-L12) calls `run_dispatch_loop` |" in after

    assert verify_mod.verify_paths(tmp_path, skip_git_check=True) == []


def test_codemap_json_line_number_sync_and_json_cli_report_schema(
    tmp_path: Path,
) -> None:
    sync_mod, verify_mod = _load_sync_and_verify()

    (tmp_path / "docs" / "flows" / "codemaps").mkdir(parents=True)
    (tmp_path / "src").mkdir(parents=True)

    (tmp_path / "src" / "orders.py").write_text(
        "\n".join(f"# pad {i}" for i in range(1, 20))
        + "\nclass OrderService:\n"
        "    def create_order(self) -> bool:\n"
        "        ok = True\n"
        "        return ok\n\n"
        "    def audit_order(self) -> int:\n"
        "        step = 1\n"
        "        return step\n",
        encoding="utf-8",
    )

    cm_path = tmp_path / "docs" / "flows" / "codemaps" / "01-orders.json"
    cm_payload = {
        "title": "Order Execution Codemap",
        "id": "orders_codemap",
        "traces": [
            {
                "id": 1,
                "locations": [
                    {
                        "id": "1a",
                        "path": "src/orders.py",
                        "lineNumber": 5,
                        "symbol": "OrderService.create_order",
                    },
                    {
                        "id": "1b",
                        "path": "src/orders.py",
                        "lineNumber": 26,
                        "symbol": "OrderService.audit_order",
                    },
                    {
                        "id": "1c",
                        "path": "src/orders.py",
                        "lineNumber": 2,
                    },
                ],
            }
        ],
    }
    cm_path.write_text(
        json.dumps(cm_payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (tmp_path / ".code-wiki.json").write_text(
        json.dumps({"support_files": ["docs/flows/codemaps/01-orders.json"]}),
        encoding="utf-8",
    )

    # Dry-run JSON output
    dry_code, dry_stdout, dry_stderr = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--format", "json"]
    )
    assert dry_code == 0, dry_stderr
    dry_json = json.loads(dry_stdout)
    assert dry_json["checked_files"] == 1
    assert dry_json["modified_files"] == ["docs/flows/codemaps/01-orders.json"]
    assert dry_json["wrote"] is False
    assert dry_json["skips"] == []
    assert len(dry_json["updates"]) == 1
    upd = dry_json["updates"][0]
    assert upd["doc_path"] == "docs/flows/codemaps/01-orders.json"
    assert upd["target_path"] == "src/orders.py"
    assert upd["old_anchor"] == "L5"
    assert upd["new_anchor"] == "L21"
    assert upd["symbols"] == ["OrderService.create_order"]
    assert upd["kind"] == "codemap"

    # --check with --format json exits 1
    chk_code, chk_stdout, _ = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--check", "--format", "json"]
    )
    assert chk_code == 1
    assert len(json.loads(chk_stdout)["updates"]) == 1

    # --write updates drifted location 1a to 21 while leaving 1b (26 inside L25-L27) and 1c untouched
    write_code, write_stdout, _ = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--write", "--format", "json"]
    )
    assert write_code == 0
    assert json.loads(write_stdout)["wrote"] is True

    raw_cm = cm_path.read_text(encoding="utf-8")
    assert raw_cm.endswith("\n")
    saved_cm = json.loads(raw_cm)
    locs = saved_cm["traces"][0]["locations"]
    assert locs[0]["lineNumber"] == 21
    assert locs[1]["lineNumber"] == 26
    assert locs[2]["lineNumber"] == 2

    assert verify_mod.verify_paths(tmp_path, skip_git_check=True) == []


def test_safe_skips_missing_ambiguous_empty_and_parse_error(tmp_path: Path) -> None:
    sync_mod, _ = _load_sync_and_verify()

    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "src").mkdir(parents=True)

    # Duplicate symbol definitions in Python & overloaded methods in Java
    (tmp_path / "src" / "dup.py").write_text(
        "# header\n"
        "import os\n"
        "if os.name == 'posix':\n"
        "    def build_client() -> str:\n"
        "        return 'posix'\n"
        "else:\n"
        "    def build_client() -> str:\n"
        "        return 'other'\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "Overloaded.java").write_text(
        "public class Overloaded {\n"
        "    public void dispatch(String id) {\n"
        "    }\n\n"
        "    public void dispatch(int code) {\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    (tmp_path / "src" / "broken.py").write_text(
        "def broken_syntax(:\n    pass\n", encoding="utf-8"
    )

    doc_md = tmp_path / "docs" / "skips.md"
    original_md = (
        "# Safe Skip Cases\n\n"
        '- Missing explicit: [dup.py](../src/dup.py#L1-L2 "symbol:does_not_exist")\n'
        '- Empty explicit: [dup.py](../src/dup.py#L1-L2 "symbol:   ")\n'
        '- Ambiguous Mode 1: [dup.py](../src/dup.py#L1-L2 "symbol:build_client")\n'
        "- Ambiguous Mode 2: [build_client](../src/dup.py#L1-L2)\n"
        "- Ambiguous Mode 3: [Overloaded.java](../src/Overloaded.java#L1)\n"
        "  - Calls `Overloaded.dispatch`\n"
        '- Parse error: [broken.py](../src/broken.py#L1 "symbol:broken_syntax")\n'
    )
    doc_md.write_text(original_md, encoding="utf-8")

    cm_json = tmp_path / "docs" / "skips.json"
    original_cm = (
        json.dumps(
            {
                "title": "Skip Codemap",
                "traces": [
                    {
                        "id": 1,
                        "locations": [
                            {
                                "id": "1a",
                                "path": "src/dup.py",
                                "lineNumber": 1,
                                "symbol": "missing_fn",
                            },
                            {
                                "id": "1b",
                                "path": "src/Overloaded.java",
                                "lineNumber": 1,
                                "symbol": "Overloaded.dispatch",
                            },
                            {
                                "id": "1c",
                                "path": "src/broken.py",
                                "lineNumber": 1,
                                "symbol": "broken_syntax",
                            },
                        ],
                    }
                ],
            },
            indent=2,
        )
        + "\n"
    )
    cm_json.write_text(original_cm, encoding="utf-8")

    (tmp_path / ".code-wiki.json").write_text(
        json.dumps({"support_files": ["docs/skips.md", "docs/skips.json"]}),
        encoding="utf-8",
    )

    # --write must NOT touch files that only have safe skips
    write_code, write_out, _ = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--write"]
    )
    assert write_code == 0
    assert "⚠️" in write_out
    assert doc_md.read_text(encoding="utf-8") == original_md
    assert cm_json.read_text(encoding="utf-8") == original_cm

    report = sync_mod.sync_anchors(tmp_path, write=False)
    assert report.updates == ()
    assert report.modified_files == ()
    reasons = [s.reason for s in report.skips]
    assert reasons.count("missing-symbol") == 2
    assert reasons.count("empty-symbol-title") == 1
    assert reasons.count("ambiguous-symbol") == 4
    assert reasons.count("parse-error") == 2

    # --check exits 1 when skips are non-empty
    chk_code, _, _ = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--check"]
    )
    assert chk_code == 1


def test_crlf_newline_preservation_cli_errors_and_arbitrary_cwd(
    tmp_path: Path,
) -> None:
    sync_mod, _ = _load_sync_and_verify()

    (tmp_path / "docs").mkdir(parents=True)
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "app.py").write_text(
        "# pad 1\n# pad 2\n# pad 3\ndef start_app() -> None:\n    return None\n",
        encoding="utf-8",
    )

    crlf_doc = tmp_path / "docs" / "crlf.md"
    crlf_doc.write_bytes(
        b"# CRLF Doc\r\n\r\n"
        b'- Entry: [app.py](../src/app.py#L1-L2 "symbol:start_app")\r\n'
    )
    no_eof_nl_doc = tmp_path / "docs" / "no_eof_nl.md"
    no_eof_nl_doc.write_bytes(
        b"# No Trailing Newline\n\n"
        b'- Entry: [app.py](../src/app.py#L1-L2 "symbol:start_app")'
    )

    report = sync_mod.sync_anchors(
        tmp_path, paths=[crlf_doc, no_eof_nl_doc], write=True
    )
    assert len(report.updates) == 2

    crlf_bytes = crlf_doc.read_bytes()
    assert b"\r\n" in crlf_bytes
    assert b"#L4-L5" in crlf_bytes
    assert crlf_bytes.endswith(b"\r\n")
    # Ensure no bare LF without preceding CR was introduced
    assert b"\n" not in crlf_bytes.replace(b"\r\n", b"")

    no_eof_bytes = no_eof_nl_doc.read_bytes()
    assert b"#L4-L5" in no_eof_bytes
    assert not no_eof_bytes.endswith(b"\n")

    # CLI error cases: --write + --check -> exit 2 with ❌ to stderr
    conflict_code, _, conflict_err = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--write", "--check"]
    )
    assert conflict_code == 2
    assert "❌" in conflict_err

    # Missing explicit --paths target -> exit 1 with ❌ to stderr
    missing_code, _, missing_err = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--paths", "docs/missing.md"]
    )
    assert missing_code == 1
    assert "❌" in missing_err

    # Empty unconfigured repo -> exit 1 with ❌ to stderr
    empty_repo = tmp_path / "empty_repo"
    empty_repo.mkdir()
    empty_code, _, empty_err = _run_cli_captured(
        sync_mod, ["--root", str(empty_repo)]
    )
    assert empty_code == 1
    assert "❌" in empty_err

    # Invalid JSON config file -> exit 1 with ❌ to stderr
    bad_cfg = tmp_path / "bad-wiki.json"
    bad_cfg.write_text("{invalid json", encoding="utf-8")
    bad_cfg_code, _, bad_cfg_err = _run_cli_captured(
        sync_mod, ["--root", str(tmp_path), "--config", "bad-wiki.json"]
    )
    assert bad_cfg_code == 1
    assert "❌" in bad_cfg_err

    # Standalone subprocess execution from /tmp CWD
    run_cwd = Path("/tmp") if Path("/tmp").is_dir() else Path(tempfile.gettempdir())
    sub_proc = subprocess.run(
        [
            sys.executable,
            str(ANCHOR_SYNC_PATH),
            "--root",
            str(tmp_path),
            "--paths",
            str(crlf_doc),
            "--check",
        ],
        cwd=run_cwd,
        capture_output=True,
        text=True,
        check=False,
    )
    assert sub_proc.returncode == 0, sub_proc.stdout + sub_proc.stderr


def test_security_containment_broken_target_skips_and_enclosing_class_mode3(
    tmp_path: Path,
) -> None:
    sync_mod, verify_mod = _load_sync_and_verify()

    repo = tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "src").mkdir(parents=True)

    # 1. [Important-1A] Write-containment guard on --paths (relative '../' and escaping symlink)
    outside_doc = tmp_path / "outside.md"
    outside_orig = '# Outside\n\n- [svc](repo/src/orders.py#L1-L2 "symbol:OrderService.create_order")\n'
    outside_doc.write_text(outside_orig, encoding="utf-8")

    escaped_raised = False
    try:
        sync_mod.sync_anchors(repo, paths=[Path("../outside.md")], write=True)
    except ValueError as exc:
        escaped_raised = True
        assert "escapes repository root" in str(exc)
    assert escaped_raised, "sync_anchors must reject --paths escaping repo_root"
    assert outside_doc.read_text(encoding="utf-8") == outside_orig

    esc_code, _, esc_err = _run_cli_captured(
        sync_mod, ["--root", str(repo), "--paths", "../outside.md", "--write"]
    )
    assert esc_code == 1
    assert "escapes repository root" in esc_err

    escape_symlink = repo / "docs" / "escape_symlink.md"
    escape_symlink.symlink_to(outside_doc)
    symlink_raised = False
    try:
        sync_mod.sync_anchors(repo, paths=[Path("docs/escape_symlink.md")], write=True)
    except ValueError as exc:
        symlink_raised = True
        assert "escapes repository root" in str(exc)
    assert symlink_raised, "sync_anchors must reject symlinks resolving outside repo_root"
    escape_symlink.unlink()

    # 2. [Important-1B] Fail-closed AnchorSkip on outside-repo & missing-target in .md and Codemap .json
    broken_md = repo / "docs" / "broken.md"
    broken_md.write_text(
        "# Broken Symbol Targets\n\n"
        '- Relative escape: [out](../../outside.py#L1-L2 "symbol:leak_fn")\n'
        '- Absolute escape: [abs](/etc/passwd#L1 "symbol:root_entry")\n'
        "- Missing py target (implicit): [deleted.py](../src/deleted.py#L10-L20)\n"
        '- Missing ts target (explicit): [gone.ts](../src/gone.ts#L1-L5 "symbol:GoneFn")\n',
        encoding="utf-8",
    )
    broken_cm = repo / "docs" / "broken.json"
    broken_cm.write_text(
        json.dumps(
            {
                "title": "Broken Codemap",
                "traces": [
                    {
                        "id": 1,
                        "locations": [
                            {
                                "id": "1a",
                                "path": "../outside.py",
                                "lineNumber": 1,
                                "symbol": "leak_fn",
                            },
                            {
                                "id": "1b",
                                "path": "/abs/escape.py",
                                "lineNumber": 2,
                                "symbol": "abs_fn",
                            },
                            {
                                "id": "1c",
                                "path": "src/deleted.py",
                                "lineNumber": 5,
                                "symbol": "deleted_fn",
                            },
                        ],
                    }
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    broken_report = sync_mod.sync_anchors(
        repo, paths=[broken_md, broken_cm], write=False
    )
    skip_reasons = [s.reason for s in broken_report.skips]
    assert skip_reasons.count("outside-repo") == 4, (
        f"Expected 4 outside-repo skips, got {broken_report.skips}"
    )
    assert skip_reasons.count("missing-target") == 3, (
        f"Expected 3 missing-target skips, got {broken_report.skips}"
    )

    chk_broken_code, _, _ = _run_cli_captured(
        sync_mod,
        [
            "--root",
            str(repo),
            "--paths",
            "docs/broken.md",
            "docs/broken.json",
            "--check",
        ],
    )
    assert chk_broken_code == 1, "sync --check must exit 1 when broken/escaping targets are skipped"

    # 3. [Important-2 & Minor-2] Enclosing-class Mode 3 convergence & multi-link non-collapse
    orders_lines = [
        "class OrderService:",  # L1
        "    def helper_a(self) -> int:",  # L2
        "        return 1",  # L3
    ]
    for i in range(4, 20):
        orders_lines.append(f"    # class body padding {i}")  # L4..L19
    orders_lines.extend(
        [
            "    def create_order(self) -> bool:",  # L20
            "        return True",  # L21
        ]
    )
    assert len(orders_lines) == 21
    (repo / "src" / "orders.py").write_text(
        "\n".join(orders_lines) + "\n", encoding="utf-8"
    )

    enclosing_md = repo / "docs" / "enclosing.md"
    enclosing_md.write_text(
        "# Enclosing Class Mode 3\n\n"
        "- Stale span inside class body: [orders.py](../src/orders.py#L5-L7)\n"
        "  - Dispatches `OrderService.create_order`\n"
        "- Two unlabeled links on one line: [part1](../src/orders.py#L5-L6) and [part2](../src/orders.py#L8-L9) for `OrderService.create_order`\n",
        encoding="utf-8",
    )

    enc_report = sync_mod.sync_anchors(repo, paths=[enclosing_md], write=True)
    assert enc_report.skips == ()
    after_enc = enclosing_md.read_text(encoding="utf-8")
    # Must converge directly to #L20-L21 without bloating to #L5-L21
    assert (
        "- Stale span inside class body: [orders.py](../src/orders.py#L20-L21)"
        in after_enc
    ), after_enc
    # Second link on the same line must NOT collapse onto #L20-L21
    assert (
        "[part1](../src/orders.py#L20-L21) and [part2](../src/orders.py#L8-L9)"
        in after_enc
    ), after_enc
    assert verify_mod.verify_paths(repo, [enclosing_md], skip_git_check=True) == []
    assert sync_mod.sync_anchors(repo, paths=[enclosing_md], write=False).updates == ()

