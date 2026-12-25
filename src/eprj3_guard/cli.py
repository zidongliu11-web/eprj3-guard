"""Command-line interface for eprj3-guard."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .diff_merge import diff_projects, merge_projects, write_merged_project
from .easyeda_bridge import execute_bridge_plan
from .gemini_advisor import DEFAULT_GEMINI_MODEL, generate_gemini_advice
from .mcp_server import serve_stdio
from .parser import JLC_PROCESS_PROFILES, parse_eprj3_project
from .verifier import VerificationReport, build_bom, export_bom_csv, verify_project


def _write_trace(trace_path: str | None, entry: dict[str, Any]) -> None:
    if not trace_path:
        return
    p = Path(trace_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "tool": "eprj3-guard",
        "version": __version__,
        **entry,
    }
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _format_verify_text(report: VerificationReport) -> str:
    status = "PASS" if report.passed else "FAIL"
    lines = [
        f"=== eprj3-guard Verification Report [{status}] ===",
        f"Project : {report.project_name}",
        f"Profile : {report.profile}",
        f"Variant : {report.variant or 'default'}",
        f"Summary : {report.error_count} ERROR, {report.warning_count} WARNING, {report.info_count} INFO",
        "",
        "Category Breakdown:",
    ]
    for cat, counts in report.summary_by_category.items():
        lines.append(
            f"  - {cat:6s}: {counts.get('ERROR', 0)} error(s), {counts.get('WARNING', 0)} warning(s)"
        )
    if report.findings:
        lines.append("")
        lines.append("Findings:")
        for f in report.findings:
            loc = f.designator or f.record_id or f.file or "-"
            extra = f" [measured={f.measured}, limit={f.limit}]" if f.measured else ""
            lines.append(f"  [{f.severity:7s}] {f.rule_id} ({f.category}) @ {loc}: {f.message}{extra}")
    return "\n".join(lines)


def _cmd_inspect(args: argparse.Namespace) -> int:
    proj = parse_eprj3_project(args.project, profile=args.profile)
    data = {
        "project_name": proj.project_name,
        "root_dir": proj.root_dir,
        "index_file": proj.index_file,
        "profile": proj.rules.profile_name,
        "schematics": [
            {
                "name": s.name,
                "group": s.group,
                "path": s.rel_path,
                "components": len(s.components),
                "wires": len(s.wires),
                "net_labels": len(s.net_labels),
            }
            for s in proj.schematics
        ],
        "pcbs": [
            {
                "name": p.name,
                "path": p.rel_path,
                "layers": p.layers,
                "footprints": len(p.footprints),
                "tracks": len(p.tracks),
                "vias": len(p.vias),
            }
            for p in proj.pcbs
        ],
        "variants": sorted(proj.variants.keys()),
        "panels": proj.panels,
        "parse_findings": [f.to_dict() for f in proj.parse_findings],
    }
    if args.format == "json":
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(f"Project: {data['project_name']} ({data['index_file']})")
        print(f"Profile: {data['profile']} | Variants: {', '.join(data['variants']) or 'none'}")
        print(f"Schematics ({len(data['schematics'])}):")
        for s in data["schematics"]:
            print(f"  - {s['path']}: {s['components']} components, {s['wires']} wires")
        print(f"PCBs ({len(data['pcbs'])}):")
        for p in data["pcbs"]:
            print(f"  - {p['path']}: {p['layers']}L, {p['footprints']} footprints, {p['tracks']} tracks, {p['vias']} vias")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    proj = parse_eprj3_project(args.project, profile=args.profile)
    report = verify_project(proj, variant_name=args.variant)
    payload = report.to_dict()

    if args.gemini or args.gemini_dry_run:
        payload["gemini_advisor"] = generate_gemini_advice(
            report,
            model=args.gemini_model,
            dry_run=bool(args.gemini_dry_run),
        )

    _write_trace(
        args.trace_log,
        {
            "command": "verify",
            "project": proj.project_name,
            "profile": report.profile,
            "variant": report.variant,
            "passed": report.passed,
            "error_count": report.error_count,
            "warning_count": report.warning_count,
        },
    )

    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(_format_verify_text(report))
        if "gemini_advisor" in payload:
            adv = payload["gemini_advisor"]
            print(f"\n--- Google Gemini Advisor ({adv.get('mode')}) ---")
            for step in adv.get("remediation_steps", []):
                print(f"  * {step}")
            if adv.get("advice_markdown"):
                print(adv["advice_markdown"])
            if adv.get("error"):
                print(f"  [!] {adv['error']}")

    return 0 if report.passed else 2


def _cmd_diff(args: argparse.Namespace) -> int:
    left = parse_eprj3_project(args.left)
    right = parse_eprj3_project(args.right)
    entries = diff_projects(left, right, ignore_ticket_only=not args.include_tickets)
    payload = {
        "left": left.project_name,
        "right": right.project_name,
        "change_count": len(entries),
        "changes": [e.to_dict() for e in entries],
    }
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"Semantic Diff ({left.project_name} -> {right.project_name}): {len(entries)} change(s)")
        for e in entries:
            fields = ", ".join(sorted(e.field_changes.keys()))
            print(f"  [{e.change_type:11s}] {e.file} | {e.label} ({e.record_id}) fields=[{fields}]")
    return 0


def _cmd_merge(args: argparse.Namespace) -> int:
    base = parse_eprj3_project(args.base)
    ours = parse_eprj3_project(args.ours)
    theirs = parse_eprj3_project(args.theirs)
    result = merge_projects(base, ours, theirs)
    payload = result.to_dict()

    if args.output and (result.clean or args.force):
        written = write_merged_project(args.base, result, args.output)
        payload["written_to"] = str(written)

    _write_trace(
        args.trace_log,
        {
            "command": "merge",
            "base": str(args.base),
            "ours": str(args.ours),
            "theirs": str(args.theirs),
            "clean": result.clean,
            "auto_merged_count": result.auto_merged_count,
            "conflict_count": len(result.conflicts),
            "written_to": payload.get("written_to", ""),
        },
    )

    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        state = "CLEAN" if result.clean else "CONFLICT"
        print(
            f"3-Way Semantic Merge [{state}]: "
            f"{result.auto_merged_count} auto-merged, {len(result.conflicts)} conflict(s)"
        )
        for c in result.conflicts:
            print(
                f"  [CONFLICT] {c.file} | {c.record_id}.{c.field}: "
                f"base={c.base_value!r} ours={c.ours_value!r} theirs={c.theirs_value!r} ({c.reason})"
            )
        if payload.get("written_to"):
            print(f"Merged project written to: {payload['written_to']}")
    return 0 if result.clean else 2


def _cmd_bom(args: argparse.Namespace) -> int:
    proj = parse_eprj3_project(args.project)
    lines, findings = build_bom(proj, variant_name=args.variant)
    csv_text = export_bom_csv(lines)
    if args.output:
        Path(args.output).write_text(csv_text, encoding="utf-8")

    if args.format == "csv":
        print(csv_text, end="")
    elif args.format == "json":
        print(
            json.dumps(
                {
                    "project": proj.project_name,
                    "variant": args.variant or "default",
                    "bom_lines": [b.to_dict() for b in lines],
                    "findings": [f.to_dict() for f in findings],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        print(f"BOM for {proj.project_name} (variant={args.variant or 'default'}): {len(lines)} unique line(s)")
        for b in lines:
            dnp_tag = " [DNP]" if b.dnp else ""
            print(
                f"  {','.join(b.designators):12s} | qty={b.quantity:2d} | {b.value:12s} | "
                f"{b.footprint:12s} | {b.lcsc_part or '-':10s}{dnp_tag}"
            )
    has_err = any(f.severity == "ERROR" for f in findings)
    return 2 if has_err else 0


def _cmd_bridge(args: argparse.Namespace) -> int:
    plan = execute_bridge_plan(args.project, action=args.action, mode=args.mode)
    if args.format == "json":
        print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"EasyEDA Pro Bridge [{plan.mode.upper()}] action={plan.action} ok={plan.ok}")
        print(f"Notes: {plan.notes}")
        for cmd in plan.commands:
            print(f"  $ {' '.join(cmd)}")
        print("Output:", json.dumps(plan.output, ensure_ascii=False))
    return 0 if plan.ok else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eprj3-guard",
        description="Deterministic EasyEDA Pro (.eprj3) verifier, semantic diff/3-way merge, lceda-pro bridge, and MCP Server.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_inspect = sub.add_parser("inspect", help="Inspect an .eprj3 project folder")
    p_inspect.add_argument("project", help="Path to .eprj3 directory or index file")
    p_inspect.add_argument("--profile", choices=sorted(JLC_PROCESS_PROFILES))
    p_inspect.add_argument("--format", choices=["text", "json"], default="text")
    p_inspect.set_defaults(func=_cmd_inspect)

    p_verify = sub.add_parser("verify", help="Run ERC + SYNC + JLCPCB DFM + BOM verification")
    p_verify.add_argument("project", help="Path to .eprj3 directory or index file")
    p_verify.add_argument("--profile", choices=sorted(JLC_PROCESS_PROFILES))
    p_verify.add_argument("--variant", help="Assembly variant name from .evar")
    p_verify.add_argument("--format", choices=["text", "json"], default="text")
    p_verify.add_argument("--trace-log", help="Append structured JSONL audit trace to this path")
    p_verify.add_argument("--gemini", action="store_true", help="Enable Google Gemini API remediation advisor")
    p_verify.add_argument("--gemini-dry-run", action="store_true", help="Run offline deterministic Gemini advisor dry-run")
    p_verify.add_argument("--gemini-model", default=DEFAULT_GEMINI_MODEL)
    p_verify.set_defaults(func=_cmd_verify)

    p_diff = sub.add_parser("diff", help="Semantic object-level diff between two .eprj3 projects")
    p_diff.add_argument("left")
    p_diff.add_argument("right")
    p_diff.add_argument("--include-tickets", action="store_true")
    p_diff.add_argument("--format", choices=["text", "json"], default="text")
    p_diff.set_defaults(func=_cmd_diff)

    p_merge = sub.add_parser("merge", help="Semantic 3-way merge (base, ours, theirs)")
    p_merge.add_argument("base")
    p_merge.add_argument("ours")
    p_merge.add_argument("theirs")
    p_merge.add_argument("--output", help="Write merged .eprj3 project to this directory")
    p_merge.add_argument("--force", action="store_true", help="Write output even if conflicts exist (keeping ours on conflicted fields)")
    p_merge.add_argument("--trace-log", help="Append JSONL audit trace")
    p_merge.add_argument("--format", choices=["text", "json"], default="text")
    p_merge.set_defaults(func=_cmd_merge)

    p_bom = sub.add_parser("bom", help="Generate variant-aware JLCPCB SMT BOM")
    p_bom.add_argument("project")
    p_bom.add_argument("--variant")
    p_bom.add_argument("--output", help="Optional CSV output path")
    p_bom.add_argument("--format", choices=["text", "csv", "json"], default="text")
    p_bom.set_defaults(func=_cmd_bom)

    p_bridge = sub.add_parser("bridge", help="Plan or execute lceda-pro CLI commands")
    p_bridge.add_argument("project")
    p_bridge.add_argument("--action", choices=["erc", "drc", "export-bom", "export-all", "doc-api"], default="drc")
    p_bridge.add_argument("--mode", choices=["auto", "live", "mock"], default="auto")
    p_bridge.add_argument("--format", choices=["text", "json"], default="text")
    p_bridge.set_defaults(func=_cmd_bridge)

    p_mcp = sub.add_parser("mcp", help="Run JSON-RPC 2.0 MCP server over stdio")
    p_mcp.set_defaults(func=lambda _args: (serve_stdio() or 0))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"eprj3-guard error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
