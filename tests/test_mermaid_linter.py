#!/usr/bin/env python3
"""Zero-dependency static Mermaid syntax linter unit tests."""

from __future__ import annotations

import importlib.util
import re
import sys
from dataclasses import FrozenInstanceError
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills" / "code-wiki" / "scripts"
MERMAID_LINTER_PATH = SCRIPTS_DIR / "mermaid_linter.py"


def _load_mermaid_linter():
    assert MERMAID_LINTER_PATH.is_file(), (
        f"Missing mermaid_linter.py: {MERMAID_LINTER_PATH}"
    )
    spec = importlib.util.spec_from_file_location(
        "mermaid_linter", MERMAID_LINTER_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_public_api_and_supported_diagram_types() -> None:
    ml = _load_mermaid_linter()

    issue = ml.MermaidIssue(line=12, message="Sample error")
    assert issue.line == 12
    assert issue.message == "Sample error"
    try:
        issue.line = 99  # type: ignore[misc]
        raise AssertionError("MermaidIssue must be a frozen dataclass")
    except FrozenInstanceError:
        pass

    assert isinstance(ml.SUPPORTED_MERMAID_DIAGRAM_TYPES, tuple)
    required_types = {
        "flowchart",
        "graph",
        "sequenceDiagram",
        "classDiagram",
        "stateDiagram",
        "stateDiagram-v2",
        "erDiagram",
        "gantt",
        "pie",
        "gitGraph",
        "journey",
        "mindmap",
        "timeline",
        "quadrantChart",
        "xychart-beta",
        "sankey-beta",
        "block-beta",
        "packet-beta",
        "kanban",
        "architecture-beta",
        "requirementDiagram",
        "zenuml",
        "C4Context",
        "C4Container",
        "C4Component",
        "C4Dynamic",
        "C4Deployment",
    }
    assert required_types <= set(ml.SUPPORTED_MERMAID_DIAGRAM_TYPES)


def test_real_repo_mermaid_diagrams_pass_with_zero_issues() -> None:
    ml = _load_mermaid_linter()
    fence_re = re.compile(r"^\s*(`{3,}|~{3,})(.*)$")

    checked_blocks = 0
    for md_rel in ("docs/architecture.md", "README.md", "README.zh-CN.md"):
        md_path = REPO_ROOT / md_rel
        assert md_path.is_file(), f"Missing {md_rel}"
        lines = md_path.read_text(encoding="utf-8").splitlines()

        active_char: str | None = None
        active_len = 0
        in_mermaid = False
        block_start = 0
        buf: list[str] = []

        for idx, line in enumerate(lines, start=1):
            m = fence_re.match(line)
            if m:
                marker, info = m.group(1), m.group(2).strip()
                if active_char is None:
                    active_char = marker[0]
                    active_len = len(marker)
                    if info.lower().split()[0:1] == ["mermaid"]:
                        in_mermaid = True
                        block_start = idx + 1
                        buf = []
                elif (
                    marker[0] == active_char
                    and len(marker) >= active_len
                    and not info
                ):
                    if in_mermaid:
                        issues = ml.lint_mermaid_lines(buf, start_line=block_start)
                        assert issues == [], (
                            f"Unexpected Mermaid issues in {md_rel}:{block_start}: {issues}"
                        )
                        checked_blocks += 1
                    active_char = None
                    active_len = 0
                    in_mermaid = False
                continue

            if in_mermaid:
                buf.append(line)

    assert checked_blocks >= 1


def test_valid_flowchart_shapes_quotes_directives_frontmatter_and_subgraphs() -> None:
    ml = _load_mermaid_linter()

    lines = [
        "---",
        "title: Core Processing Topology",
        "config:",
        "  layout: elk",
        "---",
        "%%{",
        '  init: { "theme": "base", "flowchart": { "curve": "linear" } }',
        "}%%",
        "%% Top-level comment with (parens) [brackets] and unclosed [",
        "flowchart LR",
        '    subgraph Edge["Ingress & Routing (v2)"]',
        "        direction TB",
        '        Entry(["HTTP Entry (TLS) & [H2]"])',
        "        Stadium([Clean Stadium])",
        "        Sub[[Subroutine Step]]",
        '        DB[("Primary Store (Postgres) [RW]")]',
        "        PlainDB[(Replica Store)]",
        "        Circle((Event Bus))",
        "        DoubleCircle(((Stop Signal)))",
        "        Hex{{Feature Gate}}",
        '        QuotedHex{{"Check (x) & [y]"}}',
        "        Trap1[/Input Queue/]",
        r"        Trap2[/Transform Stage\]",
        r"        Trap3[\Output Sink\]",
        r"        Trap4[\Audit Tap/]",
        "        Ribbon>Async Flag]",
        '        MetaNode@{ shape: cyl, label: "Metadata (JSON) [v10]" }',
        "        MultiMeta@{",
        '            "shape": "doc",',
        '            "label": "Multi-line {meta} (ok)"',
        "        }",
        "    end",
        "",
        "    subgraph Workers[Worker Pool]",
        '        end_node["Done (0)<br/>100%% Complete &amp; Verified"]',
        '        backend["Worker Service [Pool]"]',
        "        Simple[Plain Label<br/>Line Two &amp; Three]",
        "        Round(Simple Round)",
        "        Decide{Is Ready?}",
        "    end",
        "",
        "    Entry -->|dispatch| Sub & PlainDB",
        '    Sub -->|"retry (backoff [ms])"| Decide',
        '    Decide -- "yes (200) [ok]" --> backend',
        "    Decide -. fallback .-> end_node",
        "    backend == commit ==> DB",
        "    PlainDB---order_svc[\"Order Engine (Core)\"]",
        "    MetaNode --> MultiMeta --> Stadium --> Circle --> DoubleCircle",
        "    Hex --> QuotedHex --> Trap1 --> Trap2 --> Trap3 --> Trap4 --> Ribbon --> Round --> Simple",
        "",
        "    classDef highlight fill:rgb(20,40,60),stroke:#333,stroke-width:2px;",
        "    class Entry,end_node highlight",
        "    style backend fill:rgb(240,248,255),stroke:#1e293b",
        "    linkStyle 0 stroke:rgb(10,10,10),stroke-width:2px",
        '    click Entry call onNodeSelect(1, 2) "Inspect (detail)"',
    ]

    assert ml.lint_mermaid_lines(lines, start_line=10) == []

    # Graph TB with top-level semicolon statements and bare flowchart header
    inline_graph = [
        "graph TD",
        '    subgraph SG["Inline &amp; Group"]; A["Parse (AST)"] --> B["Emit [IR]"]; end',
    ]
    assert ml.lint_mermaid_lines(inline_graph, start_line=1) == []
    assert ml.lint_mermaid_lines(["flowchart", "  A --> B"], start_line=1) == []


def test_valid_sequence_diagram_blocks_and_unquoted_message_parens() -> None:
    ml = _load_mermaid_linter()

    lines = [
        "%%{init: {'sequence': {'mirrorActors': false}}}%%",
        "sequenceDiagram",
        "    autonumber",
        "    box rgb(240, 244, 248) Public Edge",
        "        participant Client as Web App (Next.js [App Router])",
        "        participant API as Gateway (v2)",
        "    end",
        "    participant Worker as JobProcessor",
        "    Client->>+API: POST /items (batch [1..N]); trace={ok}",
        "    rect rgba(100, 150, 200, 0.1)",
        "        par Audit Trail",
        "            API-)Worker: record_audit(actor_id, items[0])",
        "        and Main Execution",
        "            opt Cache Warm (TTL > 0)",
        "                Worker-->>Worker: lookup(cache_key [v1])",
        "            end",
        "            loop Every chunk (size=64)",
        "                critical Persist Batch",
        "                    Worker->>API: ack(chunk_id)",
        "                option Timeout (504)",
        "                    Worker-->>API: retry_later(backoff_ms)",
        "                end",
        "            end",
        "            break Quota Exceeded (429)",
        "                API-->>Client: 429 Too Many Requests {retry_after: 30}",
        "            end",
        "            alt Accepted",
        "                API-->>-Client: 202 Accepted (job_id)",
        "            else Rejected",
        "                API-->>Client: 400 Bad Request [errors]",
        "            end",
        "        end",
        "    end",
    ]
    assert ml.lint_mermaid_lines(lines, start_line=5) == []


def test_valid_state_class_er_and_other_mermaid_diagrams() -> None:
    ml = _load_mermaid_linter()

    state_lines = [
        "stateDiagram-v2",
        "    [*] --> Idle",
        '    state "Active (Workers [1..4])" as Active {',
        "        [*] --> Validating",
        "        Validating --> Running : start_job(config)",
        "    }",
        "    Idle --> Active : enqueue(task)",
        "    Active --> [*] : finish()",
    ]
    assert ml.lint_mermaid_lines(state_lines, start_line=1) == []

    class_lines = [
        "classDiagram",
        "    class SymbolIndexer {",
        "        +Set~String~ extensions",
        "        +loadFileSymbols(path: Path) SymbolIndex",
        "    }",
        "    SymbolIndexer --> SpanRecord : produces",
    ]
    assert ml.lint_mermaid_lines(class_lines, start_line=1) == []

    er_lines = [
        "erDiagram",
        "    PROJECT ||--o{ DOCUMENT : contains",
        "    DOCUMENT ||--|{ ANCHOR_LINK : references",
        "    DOCUMENT {",
        "        string path PK",
        "        string baseline_sha",
        "    }",
    ]
    assert ml.lint_mermaid_lines(er_lines, start_line=1) == []

    other_diagrams = [
        ["gantt", "    title Release Schedule", "    Task A :a1, 2026-01-01, 5d"],
        ["pie showData", '    "Python" : 60', '    "TypeScript" : 40'],
        ["gitGraph:", "    commit", "    branch feature", "    commit"],
        ["C4Context", '    Person(dev, "Developer", "Uses CLI (v0.3)")'],
        ["xychart-beta", '    x-axis [Q1, Q2, Q3]', "    bar [10, 20, 30]"],
    ]
    for diag in other_diagrams:
        assert ml.lint_mermaid_lines(diag, start_line=1) == []


def test_empty_and_header_validation_failures() -> None:
    ml = _load_mermaid_linter()

    # Empty, whitespace-only, comments-only, and closed-frontmatter-only blocks
    for empty_case in (
        [],
        ["   ", ""],
        ["%% comment only", "%%{init: {}}%%"],
        ["---", "title: Empty Body", "---", "%% still no header"],
    ):
        issues = ml.lint_mermaid_lines(empty_case, start_line=20)
        assert len(issues) == 1
        assert issues[0] == ml.MermaidIssue(20, "Empty Mermaid diagram block")

    # Unknown diagram type
    unknown_issues = ml.lint_mermaid_lines(
        ["%% header test", "notADiagram TD", "  A --> B"], start_line=30
    )
    assert len(unknown_issues) == 1
    assert unknown_issues[0] == ml.MermaidIssue(
        31, "Unrecognized Mermaid diagram type 'notADiagram'"
    )

    # Invalid flowchart / graph direction
    bad_dir_issues = ml.lint_mermaid_lines(
        ["flowchart UP", "  A --> B"], start_line=40
    )
    assert len(bad_dir_issues) == 1
    assert bad_dir_issues[0] == ml.MermaidIssue(
        40,
        "Invalid flowchart/graph direction 'UP' (expected TB, TD, BT, RL, or LR)",
    )

    bad_graph_dir = ml.lint_mermaid_lines(
        ["graph XX;", "  A --> B"], start_line=1
    )
    assert len(bad_graph_dir) == 1
    assert bad_graph_dir[0] == ml.MermaidIssue(
        1,
        "Invalid flowchart/graph direction 'XX' (expected TB, TD, BT, RL, or LR)",
    )


def test_unclosed_frontmatter_and_directive_failures() -> None:
    ml = _load_mermaid_linter()

    fm_issues = ml.lint_mermaid_lines(
        ["", "---", "title: Missing closing dashes", "flowchart LR", "  A --> B"],
        start_line=10,
    )
    assert len(fm_issues) == 1
    assert fm_issues[0] == ml.MermaidIssue(
        11, "Unclosed Mermaid YAML frontmatter ('---')"
    )

    dir_single = ml.lint_mermaid_lines(
        ["%%{init: {'theme': 'dark'}", "flowchart LR", "  A --> B"],
        start_line=50,
    )
    assert len(dir_single) == 1
    assert dir_single[0] == ml.MermaidIssue(
        50, "Unclosed Mermaid directive ('%%{ ... }%%')"
    )

    dir_mid_diagram = ml.lint_mermaid_lines(
        ["flowchart LR", "  A --> B", "  %%{init: {"],
        start_line=1,
    )
    assert len(dir_mid_diagram) == 1
    assert dir_mid_diagram[0] == ml.MermaidIssue(
        3, "Unclosed Mermaid directive ('%%{ ... }%%')"
    )


def test_unbalanced_structural_blocks_in_flowchart_and_sequence_diagram() -> None:
    ml = _load_mermaid_linter()

    # Unclosed outer subgraph (inner subgraph is properly closed)
    unclosed_sg = ml.lint_mermaid_lines(
        [
            "flowchart TD",
            '    subgraph Outer["Outer Scope"]',
            '        subgraph Inner["Inner Scope"]',
            "            A --> B",
            "        end",
            "    A --> C",
        ],
        start_line=100,
    )
    assert len(unclosed_sg) == 1
    assert unclosed_sg[0].line == 101
    assert "subgraph" in unclosed_sg[0].message.lower()

    # Stray end in flowchart
    stray_end_fc = ml.lint_mermaid_lines(
        [
            "flowchart LR",
            "    A --> B",
            "    end",
        ],
        start_line=10,
    )
    assert len(stray_end_fc) == 1
    assert stray_end_fc[0].line == 12
    assert "end" in stray_end_fc[0].message.lower()

    # Unclosed opt and par in sequenceDiagram
    unclosed_seq = ml.lint_mermaid_lines(
        [
            "sequenceDiagram",
            "    par Parallel Work",
            "        Client->>API: ping()",
            "    and Secondary",
            "        opt Optional Step",
            "            API-->>Client: pong()",
            "    end",
        ],
        start_line=200,
    )
    assert len(unclosed_seq) == 1
    assert unclosed_seq[0].line == 201
    assert "par" in unclosed_seq[0].message

    unclosed_opt = ml.lint_mermaid_lines(
        [
            "sequenceDiagram",
            "    opt Cache Hit",
            "        API-->>Client: cached()",
        ],
        start_line=1,
    )
    assert len(unclosed_opt) == 1
    assert unclosed_opt[0].line == 2
    assert "opt" in unclosed_opt[0].message

    # Stray end in sequenceDiagram
    stray_end_seq = ml.lint_mermaid_lines(
        [
            "sequenceDiagram",
            "    Client->>API: request()",
            "    end",
        ],
        start_line=5,
    )
    assert len(stray_end_seq) == 1
    assert stray_end_seq[0].line == 7
    assert "end" in stray_end_seq[0].message.lower()


def test_flowchart_unquoted_special_characters_and_unclosed_delimiters() -> None:
    ml = _load_mermaid_linter()

    # 1. Unquoted parens/brackets in square, round, diamond, compound shapes, and after edge pipes
    trap_lines = [
        "flowchart TD",
        "    A[Verify (AST)] --> B(Load [Config])",
        "    B -->|yes| C{Ready (v2)?}",
        "    C -- ok --> DB[(Store (Primary))]",
    ]
    issues = ml.lint_mermaid_lines(trap_lines, start_line=10)
    assert issues == [
        ml.MermaidIssue(
            11,
            'Unquoted special character in flowchart node \'A\' label; wrap the label in double quotes, e.g. A["..."]',
        ),
        ml.MermaidIssue(
            11,
            'Unquoted special character in flowchart node \'B\' label; wrap the label in double quotes, e.g. B["..."]',
        ),
        ml.MermaidIssue(
            12,
            'Unquoted special character in flowchart node \'C\' label; wrap the label in double quotes, e.g. C["..."]',
        ),
        ml.MermaidIssue(
            13,
            'Unquoted special character in flowchart node \'DB\' label; wrap the label in double quotes, e.g. DB["..."]',
        ),
    ]

    # 2. Unclosed quote in node label (both EOF and followed by valid quoted node on next line)
    unclosed_q_eof = ml.lint_mermaid_lines(
        ["flowchart LR", '    A["unterminated'], start_line=1
    )
    assert len(unclosed_q_eof) == 1
    assert unclosed_q_eof[0].line == 2
    assert "'A'" in unclosed_q_eof[0].message
    assert "quote" in unclosed_q_eof[0].message.lower()

    unclosed_q_next_line = ml.lint_mermaid_lines(
        [
            "flowchart LR",
            '    A["unterminated]',
            '    B["Valid (ok)"] --> C["Also [ok]"]',
        ],
        start_line=20,
    )
    assert len(unclosed_q_next_line) == 1
    assert unclosed_q_next_line[0].line == 21
    assert "'A'" in unclosed_q_next_line[0].message

    # 3. Unclosed node shape delimiters
    unclosed_sq = ml.lint_mermaid_lines(
        ["flowchart LR", "    A[unclosed"], start_line=30
    )
    assert len(unclosed_sq) == 1
    assert unclosed_sq[0].line == 31
    assert "'A'" in unclosed_sq[0].message

    unclosed_stadium = ml.lint_mermaid_lines(
        ["flowchart LR", "    S([unclosed]"], start_line=40
    )
    assert len(unclosed_stadium) == 1
    assert unclosed_stadium[0].line == 41
    assert "'S'" in unclosed_stadium[0].message

    unclosed_meta = ml.lint_mermaid_lines(
        ["flowchart LR", '    M@{ shape: "cyl"'], start_line=50
    )
    assert len(unclosed_meta) == 1
    assert unclosed_meta[0].line == 51
    assert "'M'" in unclosed_meta[0].message


def test_advanced_edge_cases_multiline_quotes_single_quotes_and_keyword_prefixes() -> None:
    ml = _load_mermaid_linter()

    # Valid tricky constructs: multiline double-quoted node with 'end' inside,
    # unquoted 100%% inside brackets, apostrophe in unquoted label, keyword-like node IDs,
    # v11 named edges `e1@-->`, and `end;` / `end %% comment` closers.
    valid_advanced = [
        "flowchart LR",
        "    subgraph LayerA",
        '        Multi["First line',
        "        end",
        '        Last (line) [ok]"] e1@--> Pct[Progress 100%%]',
        "        e1@{ animate: true }",
        "        Pct --> Apostrophe[Worker's Queue]",
        "        Apostrophe --> SingleQ['Clean Label']",
        "        SingleQ --> subgraph_node[\"Subgraph Adapter\"]",
        "        subgraph_node --> end",
        "        end --> Target[\"Final (&quot;strict&quot;) \\\"ok\\\"\"]",
        "    end; %% close LayerA",
    ]
    assert ml.lint_mermaid_lines(valid_advanced, start_line=1) == []

    # Single-quoted node with parens is still flagged (Mermaid requires double quotes),
    # and unclosed single quote + unclosed edge pipe are flagged accurately.
    sq_special = ml.lint_mermaid_lines(
        ["flowchart LR", "    SQ['Parse (AST)']"], start_line=10
    )
    assert sq_special == [
        ml.MermaidIssue(
            11,
            'Unquoted special character in flowchart node \'SQ\' label; wrap the label in double quotes, e.g. SQ["..."]',
        )
    ]

    sq_unclosed = ml.lint_mermaid_lines(
        ["flowchart LR", "    SQ['unterminated]"], start_line=20
    )
    assert len(sq_unclosed) == 1
    assert sq_unclosed[0].line == 21
    assert "'SQ'" in sq_unclosed[0].message

    pipe_unclosed = ml.lint_mermaid_lines(
        ["flowchart LR", "    A -->|missing closing pipe B"], start_line=30
    )
    assert len(pipe_unclosed) == 1
    assert pipe_unclosed[0].line == 31
    assert "pipe" in pipe_unclosed[0].message.lower()


def test_subgraph_bracketed_headers_and_ribbon_html_entity_semicolons() -> None:
    ml = _load_mermaid_linter()

    # Valid free-text subgraph with parens (no '[' immediately after first ID),
    # valid double-quoted subgraph id["..."], and valid asymmetric ribbon with HTML entity `;`
    valid_lines = [
        "flowchart LR",
        "    subgraph Backend (v2)",
        '        Ribbon>Async &amp; Flag &#59; Ready] --> Next["Step (2)"]; Next --> Done',
        "    end",
        '    subgraph QuotedSG["Gateway (v3)"]',
        "        Done --> Out",
        "    end",
    ]
    assert ml.lint_mermaid_lines(valid_lines, start_line=1) == []

    # Invalid unquoted parens in bracketed `subgraph SG[Backend (v2)]`
    bad_sg_parens = ml.lint_mermaid_lines(
        [
            "flowchart TD",
            "    subgraph SG[Backend (v2)]",
            "        A --> B",
            "    end",
        ],
        start_line=10,
    )
    assert len(bad_sg_parens) == 1
    assert bad_sg_parens[0].line == 11
    assert "'SG'" in bad_sg_parens[0].message

    # Unclosed quote in `subgraph SG["Unclosed]`
    bad_sg_quote = ml.lint_mermaid_lines(
        [
            "flowchart TD",
            '    subgraph SG["Unclosed]',
            '        A["Valid Node"] --> B',
            "    end",
        ],
        start_line=20,
    )
    assert len(bad_sg_quote) == 1
    assert bad_sg_quote[0].line == 21
    assert "'SG'" in bad_sg_quote[0].message
    assert "quote" in bad_sg_quote[0].message.lower()

    # Unclosed bracket in `subgraph SG[Unclosed`
    bad_sg_bracket = ml.lint_mermaid_lines(
        [
            "flowchart TD",
            "    subgraph SG[Unclosed",
            "        A --> B",
            "    end",
        ],
        start_line=30,
    )
    assert len(bad_sg_bracket) == 1
    assert bad_sg_bracket[0].line == 31
    assert "'SG'" in bad_sg_bracket[0].message

    # Unquoted parens inside asymmetric ribbon containing HTML entity `;` must report unquoted special char
    bad_ribbon = ml.lint_mermaid_lines(
        ["flowchart LR", "    Ribbon>Async &amp; (Flag)] --> Next"],
        start_line=40,
    )
    assert len(bad_ribbon) == 1
    assert bad_ribbon[0].line == 41
    assert "Unquoted special character" in bad_ribbon[0].message
    assert "'Ribbon'" in bad_ribbon[0].message


if __name__ == "__main__":
    for _name, _fn in list(globals().items()):
        if _name.startswith("test_") and callable(_fn):
            _fn()
            print(f"PASS {_name}")
