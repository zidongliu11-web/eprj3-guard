"""Standard JSON-RPC 2.0 Model Context Protocol (MCP) stdio server for eprj3-guard."""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from . import __version__
from .diff_merge import diff_projects, merge_projects, write_merged_project
from .easyeda_bridge import execute_bridge_plan
from .parser import parse_eprj3_project
from .verifier import build_bom, export_bom_csv, verify_project

MCP_PROTOCOL_VERSION = "2024-11-05"

TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "name": "eprj3_inspect",
        "description": "Inspect an EasyEDA Pro .eprj3 project directory: sheets, PCBs, components, nets, variants, and active design rules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string", "description": "Path to .eprj3 folder or index file."},
                "profile": {"type": "string", "description": "Optional JLC process profile override."},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "eprj3_verify",
        "description": "Run deterministic SCHEMA + ERC + SCH-PCB SYNC + JLCPCB DFM + BOM verification on an .eprj3 project.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "profile": {"type": "string", "enum": ["jlc-2layer-standard", "jlc-4layer-standard", "jlc-high-precision"]},
                "variant": {"type": "string", "description": "Optional assembly variant name from .evar."},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "eprj3_diff",
        "description": "Compute semantic object-level diff between two .eprj3 project directories.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "left_path": {"type": "string"},
                "right_path": {"type": "string"},
                "ignore_ticket_only": {"type": "boolean", "default": True},
            },
            "required": ["left_path", "right_path"],
        },
    },
    {
        "name": "eprj3_merge",
        "description": "Perform semantic 3-way merge of base/ours/theirs .eprj3 projects with conflict detection.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "base_path": {"type": "string"},
                "ours_path": {"type": "string"},
                "theirs_path": {"type": "string"},
                "output_dir": {"type": "string", "description": "Optional output directory to write clean merge."},
            },
            "required": ["base_path", "ours_path", "theirs_path"],
        },
    },
    {
        "name": "eprj3_bom_export",
        "description": "Generate variant-aware JLCPCB SMT BOM (JSON + CSV) from an .eprj3 project.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "variant": {"type": "string"},
            },
            "required": ["project_path"],
        },
    },
    {
        "name": "easyeda_cli_plan",
        "description": "Plan or execute lceda-pro CLI commands (erc, drc, export-bom, export-all, doc-api) in auto/live/mock mode.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "project_path": {"type": "string"},
                "action": {"type": "string", "enum": ["erc", "drc", "export-bom", "export-all", "doc-api"]},
                "mode": {"type": "string", "enum": ["auto", "live", "mock"], "default": "auto"},
            },
            "required": ["project_path"],
        },
    },
]


def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    if name == "eprj3_inspect":
        proj = parse_eprj3_project(arguments["project_path"], profile=arguments.get("profile"))
        return {
            "project_name": proj.project_name,
            "index_file": proj.index_file,
            "profile": proj.rules.profile_name,
            "schematic_count": len(proj.schematics),
            "pcb_count": len(proj.pcbs),
            "component_count": sum(len(s.components) for s in proj.schematics),
            "pcb_footprint_count": sum(len(p.footprints) for p in proj.pcbs),
            "pcb_track_count": sum(len(p.tracks) for p in proj.pcbs),
            "pcb_via_count": sum(len(p.vias) for p in proj.pcbs),
            "variants": sorted(proj.variants.keys()),
            "parse_errors": sum(1 for f in proj.parse_findings if f.severity == "ERROR"),
        }

    if name == "eprj3_verify":
        proj = parse_eprj3_project(arguments["project_path"], profile=arguments.get("profile"))
        report = verify_project(proj, variant_name=arguments.get("variant"))
        return report.to_dict()

    if name == "eprj3_diff":
        left = parse_eprj3_project(arguments["left_path"])
        right = parse_eprj3_project(arguments["right_path"])
        entries = diff_projects(
            left, right, ignore_ticket_only=bool(arguments.get("ignore_ticket_only", True))
        )
        return {"change_count": len(entries), "changes": [e.to_dict() for e in entries]}

    if name == "eprj3_merge":
        base = parse_eprj3_project(arguments["base_path"])
        ours = parse_eprj3_project(arguments["ours_path"])
        theirs = parse_eprj3_project(arguments["theirs_path"])
        result = merge_projects(base, ours, theirs)
        payload = result.to_dict()
        out_dir = arguments.get("output_dir")
        if out_dir and result.clean:
            written = write_merged_project(arguments["base_path"], result, out_dir)
            payload["written_to"] = str(written)
        return payload

    if name == "eprj3_bom_export":
        proj = parse_eprj3_project(arguments["project_path"])
        lines, findings = build_bom(proj, variant_name=arguments.get("variant"))
        return {
            "bom_lines": [b.to_dict() for b in lines],
            "csv": export_bom_csv(lines),
            "findings": [f.to_dict() for f in findings],
        }

    if name == "easyeda_cli_plan":
        plan = execute_bridge_plan(
            arguments["project_path"],
            action=str(arguments.get("action", "drc")),
            mode=str(arguments.get("mode", "auto")),
        )
        return plan.to_dict()

    raise ValueError(f"Unknown MCP tool: {name}")


def handle_jsonrpc_request(request: dict[str, Any]) -> dict[str, Any] | None:
    """Process one JSON-RPC 2.0 MCP message and return response dict (or None for notifications)."""
    req_id = request.get("id")
    method = request.get("method", "")
    params = request.get("params") or {}

    if method == "notifications/initialized":
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "eprj3-guard", "version": __version__},
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS_SPEC}}

    if method == "tools/call":
        tool_name = params.get("name", "")
        tool_args = params.get("arguments") or {}
        try:
            data = call_tool(tool_name, tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}
                    ],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Error: {exc}"}],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def serve_stdio(stdin: TextIO = sys.stdin, stdout: TextIO = sys.stdout) -> None:
    """Run line-delimited JSON-RPC 2.0 MCP server over stdio."""
    for raw_line in stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            err = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            stdout.write(json.dumps(err, ensure_ascii=False) + "\n")
            stdout.flush()
            continue
        resp = handle_jsonrpc_request(req)
        if resp is not None:
            stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            stdout.flush()
