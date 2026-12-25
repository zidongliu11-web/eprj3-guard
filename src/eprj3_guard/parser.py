"""Parser and serializer for EasyEDA Pro (.eprj3) folder projects and || log-documents."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import (
    AssemblyVariant,
    CheckFinding,
    DesignRules,
    Eprj3Project,
    LogRecord,
    NetLabel,
    PcbBoardOutline,
    PcbDocument,
    PcbFootprint,
    PcbPad,
    PcbTrack,
    PcbVia,
    SchematicComponent,
    SchematicPage,
    SchematicPin,
    SchematicWire,
)

JLC_PROCESS_PROFILES: dict[str, DesignRules] = {
    "jlc-2layer-standard": DesignRules(
        profile_name="jlc-2layer-standard",
        layers=2,
        min_trace_width_mm=0.127,
        min_clearance_mm=0.127,
        min_via_drill_mm=0.30,
        min_via_diameter_mm=0.45,
        min_annular_ring_mm=0.075,
        min_edge_clearance_mm=0.30,
        min_power_trace_width_mm=0.30,
        min_track_angle_deg=45.0,
    ),
    "jlc-4layer-standard": DesignRules(
        profile_name="jlc-4layer-standard",
        layers=4,
        min_trace_width_mm=0.090,
        min_clearance_mm=0.090,
        min_via_drill_mm=0.20,
        min_via_diameter_mm=0.35,
        min_annular_ring_mm=0.075,
        min_edge_clearance_mm=0.30,
        min_power_trace_width_mm=0.25,
        min_track_angle_deg=45.0,
    ),
    "jlc-high-precision": DesignRules(
        profile_name="jlc-high-precision",
        layers=6,
        min_trace_width_mm=0.076,
        min_clearance_mm=0.076,
        min_via_drill_mm=0.15,
        min_via_diameter_mm=0.25,
        min_annular_ring_mm=0.050,
        min_edge_clearance_mm=0.25,
        min_power_trace_width_mm=0.25,
        min_track_angle_deg=45.0,
    ),
}


def get_process_profile(profile_name: str) -> DesignRules:
    if profile_name not in JLC_PROCESS_PROFILES:
        valid = ", ".join(sorted(JLC_PROCESS_PROFILES))
        raise ValueError(f"Unknown JLC process profile '{profile_name}'. Valid: {valid}")
    base = JLC_PROCESS_PROFILES[profile_name]
    return DesignRules(**base.to_dict())


def parse_log_file(
    file_path: Path, rel_path: str
) -> tuple[list[LogRecord], list[CheckFinding]]:
    """Parse an EasyEDA Pro .esch2 / .epcb2 / .epan2 log-document file.

    Format:
      {outer consistency metadata JSON} || {inner atomic key-value JSON}
    Also accepts single-JSON-object lines for compatibility.
    Malformed lines produce SCHEMA-001 findings rather than crashing.
    """
    records: list[LogRecord] = []
    findings: list[CheckFinding] = []

    try:
        raw_text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-000",
                severity="ERROR",
                category="SCHEMA",
                file=rel_path,
                message=f"Unable to read file: {exc}",
                suggestion="Check file permissions and UTF-8 encoding.",
            )
        )
        return records, findings

    for line_no, raw_line in enumerate(raw_text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("//"):
            continue

        if "||" in stripped:
            parts = stripped.split("||", 1)
            outer_raw, inner_raw = parts[0].strip(), parts[1].strip()
            try:
                outer = json.loads(outer_raw)
                inner = json.loads(inner_raw)
            except json.JSONDecodeError as exc:
                findings.append(
                    CheckFinding(
                        rule_id="SCHEMA-001",
                        severity="ERROR",
                        category="SCHEMA",
                        file=rel_path,
                        message=f"Malformed || log-document JSON at line {line_no}: {exc}",
                        suggestion="Repair JSON syntax on both sides of '||' delimiter.",
                    )
                )
                continue
            if not isinstance(outer, dict) or not isinstance(inner, dict):
                findings.append(
                    CheckFinding(
                        rule_id="SCHEMA-002",
                        severity="ERROR",
                        category="SCHEMA",
                        file=rel_path,
                        message=f"Expected JSON objects on both sides of '||' at line {line_no}.",
                        suggestion="Ensure outer and inner payloads are JSON objects.",
                    )
                )
                continue
        else:
            try:
                obj = json.loads(stripped)
            except json.JSONDecodeError as exc:
                findings.append(
                    CheckFinding(
                        rule_id="SCHEMA-001",
                        severity="ERROR",
                        category="SCHEMA",
                        file=rel_path,
                        message=f"Malformed record at line {line_no} (missing '||' and invalid JSON): {exc}",
                        suggestion="Restore EasyEDA Pro '{outer} || {inner}' record syntax.",
                    )
                )
                continue
            if not isinstance(obj, dict):
                findings.append(
                    CheckFinding(
                        rule_id="SCHEMA-002",
                        severity="ERROR",
                        category="SCHEMA",
                        file=rel_path,
                        message=f"Expected JSON object at line {line_no}.",
                        suggestion="Each log-document line must encode a JSON object.",
                    )
                )
                continue
            outer = {
                "type": obj.get("type", "UNKNOWN"),
                "id": obj.get("id", f"line-{line_no}"),
                "ticket": obj.get("ticket", 1),
            }
            inner = {k: v for k, v in obj.items() if k not in ("type", "id", "ticket")}

        rec_type = str(outer.get("type", "")).strip()
        rec_id = str(outer.get("id", "")).strip()
        if not rec_type or not rec_id:
            findings.append(
                CheckFinding(
                    rule_id="SCHEMA-003",
                    severity="ERROR",
                    category="SCHEMA",
                    file=rel_path,
                    message=f"Missing required outer 'type' or 'id' at line {line_no}.",
                    suggestion="Include non-empty 'type' and 'id' UUID in outer metadata.",
                )
            )
            continue

        try:
            ticket = int(outer.get("ticket", 1))
        except (TypeError, ValueError):
            ticket = 1

        records.append(
            LogRecord(
                line_no=line_no,
                record_type=rec_type.upper(),
                record_id=rec_id,
                ticket=ticket,
                outer=outer,
                inner=inner,
                source_file=rel_path,
            )
        )

    return records, findings


def serialize_log_records(records: list[LogRecord]) -> str:
    """Serialize LogRecords back into deterministic EasyEDA Pro || format."""
    if not records:
        return ""
    return "\n".join(rec.to_log_line() for rec in records) + "\n"


def write_log_records(file_path: Path, records: list[LogRecord]) -> None:
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(serialize_log_records(records), encoding="utf-8")


def _as_float(val: Any, default: float = 0.0) -> float:
    try:
        return float(val)
    except (TypeError, ValueError):
        return default


def _parse_points(raw_points: Any) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    if not isinstance(raw_points, list):
        return pts
    for p in raw_points:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            pts.append((_as_float(p[0]), _as_float(p[1])))
        elif isinstance(p, dict) and "x" in p and "y" in p:
            pts.append((_as_float(p["x"]), _as_float(p["y"])))
    return pts


def _build_schematic_page(
    name: str, group: str, rel_path: str, records: list[LogRecord]
) -> SchematicPage:
    page = SchematicPage(name=name, group=group, rel_path=rel_path, records=records)
    comp_by_id: dict[str, SchematicComponent] = {}
    comp_by_des: dict[str, SchematicComponent] = {}

    for rec in records:
        data = rec.inner
        if rec.record_type in ("COMPONENT", "PART", "SYMBOL"):
            des = str(data.get("designator", "")).strip()
            comp = SchematicComponent(
                record_id=rec.record_id,
                designator=des,
                value=str(data.get("value", "")).strip(),
                footprint=str(data.get("footprint", "")).strip(),
                lcsc_part=str(
                    data.get("lcsc_part", data.get("supplier_part", ""))
                ).strip(),
                manufacturer=str(data.get("manufacturer", "")).strip(),
                mpn=str(data.get("mpn", "")).strip(),
                dnp=bool(data.get("dnp", False)),
                is_ic=bool(data.get("is_ic", des.upper().startswith("U"))),
                x=_as_float(data.get("x", 0.0)),
                y=_as_float(data.get("y", 0.0)),
                source_file=rel_path,
                attributes=dict(data),
            )
            # Inline pins if embedded in component record
            for idx, pin_raw in enumerate(data.get("pins", []), start=1):
                if isinstance(pin_raw, dict):
                    comp.pins.append(
                        SchematicPin(
                            pin_id=str(pin_raw.get("id", f"{rec.record_id}:p{idx}")),
                            component_id=rec.record_id,
                            designator=des,
                            pin_number=str(pin_raw.get("number", idx)),
                            pin_name=str(pin_raw.get("name", f"P{idx}")),
                            pin_type=str(pin_raw.get("type", "PASSIVE")).upper(),
                            x=_as_float(pin_raw.get("x", comp.x)),
                            y=_as_float(pin_raw.get("y", comp.y)),
                            net=str(pin_raw.get("net", "")).strip(),
                        )
                    )
            page.components.append(comp)
            comp_by_id[rec.record_id] = comp
            if des:
                comp_by_des[des] = comp
        elif rec.record_type == "WIRE":
            pts = _parse_points(data.get("points", []))
            if not pts and "x1" in data and "y1" in data and "x2" in data and "y2" in data:
                pts = [
                    (_as_float(data["x1"]), _as_float(data["y1"])),
                    (_as_float(data["x2"]), _as_float(data["y2"])),
                ]
            page.wires.append(
                SchematicWire(
                    record_id=rec.record_id,
                    net=str(data.get("net", "")).strip(),
                    points=pts,
                    source_file=rel_path,
                )
            )
        elif rec.record_type in ("NETLABEL", "NET_LABEL", "POWER", "PORT"):
            is_power = rec.record_type == "POWER" or bool(data.get("is_power", False))
            is_port = rec.record_type == "PORT" or bool(data.get("is_port", False))
            page.net_labels.append(
                NetLabel(
                    record_id=rec.record_id,
                    net=str(data.get("net", data.get("name", ""))).strip(),
                    x=_as_float(data.get("x", 0.0)),
                    y=_as_float(data.get("y", 0.0)),
                    is_power=is_power,
                    is_port=is_port,
                    source_file=rel_path,
                )
            )

    # Second pass for standalone PIN records
    for rec in records:
        if rec.record_type != "PIN":
            continue
        data = rec.inner
        cid = str(data.get("component_id", "")).strip()
        des = str(data.get("designator", "")).strip()
        parent = comp_by_id.get(cid) or comp_by_des.get(des)
        pin = SchematicPin(
            pin_id=rec.record_id,
            component_id=cid or (parent.record_id if parent else ""),
            designator=des or (parent.designator if parent else ""),
            pin_number=str(data.get("number", "")),
            pin_name=str(data.get("name", "")),
            pin_type=str(data.get("type", "PASSIVE")).upper(),
            x=_as_float(data.get("x", 0.0)),
            y=_as_float(data.get("y", 0.0)),
            net=str(data.get("net", "")).strip(),
        )
        if parent is not None:
            parent.pins.append(pin)

    return page


def _build_pcb_document(name: str, rel_path: str, records: list[LogRecord]) -> PcbDocument:
    pcb = PcbDocument(name=name, rel_path=rel_path, records=records)
    fp_by_des: dict[str, PcbFootprint] = {}

    for rec in records:
        data = rec.inner
        if rec.record_type in ("BOARD_META", "STACKUP"):
            if "layers" in data:
                try:
                    pcb.layers = int(data["layers"])
                except (TypeError, ValueError):
                    pass
        elif rec.record_type in ("BOARD_OUTLINE", "OUTLINE"):
            if all(k in data for k in ("min_x", "min_y", "max_x", "max_y")):
                pcb.outline = PcbBoardOutline(
                    min_x=_as_float(data["min_x"]),
                    min_y=_as_float(data["min_y"]),
                    max_x=_as_float(data["max_x"]),
                    max_y=_as_float(data["max_y"]),
                )
            elif "width_mm" in data and "height_mm" in data:
                ox = _as_float(data.get("x", 0.0))
                oy = _as_float(data.get("y", 0.0))
                pcb.outline = PcbBoardOutline(
                    min_x=ox,
                    min_y=oy,
                    max_x=ox + _as_float(data["width_mm"]),
                    max_y=oy + _as_float(data["height_mm"]),
                )
        elif rec.record_type in ("FOOTPRINT", "COMPONENT", "PCB_COMPONENT"):
            des = str(data.get("designator", "")).strip()
            fp = PcbFootprint(
                record_id=rec.record_id,
                designator=des,
                footprint=str(data.get("footprint", "")).strip(),
                layer=str(data.get("layer", "TopLayer")).strip(),
                x=_as_float(data.get("x", 0.0)),
                y=_as_float(data.get("y", 0.0)),
                rotation=_as_float(data.get("rotation", 0.0)),
                source_file=rel_path,
            )
            for idx, pad_raw in enumerate(data.get("pads", []), start=1):
                if isinstance(pad_raw, dict):
                    fp.pads.append(
                        PcbPad(
                            pad_id=str(pad_raw.get("id", f"{rec.record_id}:pad{idx}")),
                            component_designator=des,
                            pad_number=str(pad_raw.get("number", idx)),
                            net=str(pad_raw.get("net", "")).strip(),
                            layer=str(pad_raw.get("layer", fp.layer)).strip(),
                            x=_as_float(pad_raw.get("x", fp.x)),
                            y=_as_float(pad_raw.get("y", fp.y)),
                            width_mm=_as_float(pad_raw.get("width_mm", 0.8)),
                            height_mm=_as_float(pad_raw.get("height_mm", 0.8)),
                            drill_mm=_as_float(pad_raw.get("drill_mm", 0.0)),
                        )
                    )
            pcb.footprints.append(fp)
            if des:
                fp_by_des[des] = fp
        elif rec.record_type in ("TRACK", "TRACE"):
            pts = _parse_points(data.get("points", []))
            if not pts and all(k in data for k in ("x1", "y1", "x2", "y2")):
                pts = [
                    (_as_float(data["x1"]), _as_float(data["y1"])),
                    (_as_float(data["x2"]), _as_float(data["y2"])),
                ]
            pcb.tracks.append(
                PcbTrack(
                    record_id=rec.record_id,
                    net=str(data.get("net", "")).strip(),
                    layer=str(data.get("layer", "TopLayer")).strip(),
                    width_mm=_as_float(data.get("width_mm", 0.254)),
                    points=pts,
                    source_file=rel_path,
                )
            )
        elif rec.record_type == "VIA":
            pcb.vias.append(
                PcbVia(
                    record_id=rec.record_id,
                    net=str(data.get("net", "")).strip(),
                    x=_as_float(data.get("x", 0.0)),
                    y=_as_float(data.get("y", 0.0)),
                    drill_mm=_as_float(data.get("drill_mm", 0.30)),
                    diameter_mm=_as_float(data.get("diameter_mm", 0.60)),
                    source_file=rel_path,
                )
            )

    # Standalone PAD records
    for rec in records:
        if rec.record_type != "PAD":
            continue
        data = rec.inner
        des = str(data.get("designator", "")).strip()
        pad = PcbPad(
            pad_id=rec.record_id,
            component_designator=des,
            pad_number=str(data.get("number", "")),
            net=str(data.get("net", "")).strip(),
            layer=str(data.get("layer", "TopLayer")).strip(),
            x=_as_float(data.get("x", 0.0)),
            y=_as_float(data.get("y", 0.0)),
            width_mm=_as_float(data.get("width_mm", 0.8)),
            height_mm=_as_float(data.get("height_mm", 0.8)),
            drill_mm=_as_float(data.get("drill_mm", 0.0)),
        )
        if des in fp_by_des:
            fp_by_des[des].pads.append(pad)

    return pcb


def _apply_ecfg_rules(ecfg_path: Path, rel_path: str, rules: DesignRules, findings: list[CheckFinding]) -> None:
    try:
        cfg = json.loads(ecfg_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-004",
                severity="WARNING",
                category="SCHEMA",
                file=rel_path,
                message=f"Invalid .ecfg design rules JSON: {exc}",
                suggestion="Fix JSON syntax in .ecfg file or regenerate rules from EasyEDA Pro.",
            )
        )
        return
    if not isinstance(cfg, dict):
        return
    rule_map = cfg.get("rules", cfg)
    if not isinstance(rule_map, dict):
        return
    for key in (
        "min_trace_width_mm",
        "min_clearance_mm",
        "min_via_drill_mm",
        "min_via_diameter_mm",
        "min_annular_ring_mm",
        "min_edge_clearance_mm",
        "min_power_trace_width_mm",
        "min_track_angle_deg",
    ):
        if key in rule_map:
            setattr(rules, key, _as_float(rule_map[key], getattr(rules, key)))
    if "layers" in rule_map:
        try:
            rules.layers = int(rule_map["layers"])
        except (TypeError, ValueError):
            pass


def _parse_evar_file(
    evar_path: Path, rel_path: str, findings: list[CheckFinding]
) -> dict[str, AssemblyVariant]:
    variants: dict[str, AssemblyVariant] = {}
    try:
        raw = evar_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-005",
                severity="WARNING",
                category="SCHEMA",
                file=rel_path,
                message=f"Unable to read .evar variant file: {exc}",
            )
        )
        return variants

    if not raw:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-005",
                severity="WARNING",
                category="SCHEMA",
                file=rel_path,
                message="Empty .evar assembly variant file.",
                suggestion="Populate valid JSON variant definitions or remove unused .evar file.",
            )
        )
        return variants

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-005",
                severity="WARNING",
                category="SCHEMA",
                file=rel_path,
                message=f"Malformed .evar JSON: {exc}",
            )
        )
        return variants

    raw_variants = data.get("variants", []) if isinstance(data, dict) else []
    if isinstance(raw_variants, list):
        for item in raw_variants:
            if not isinstance(item, dict) or not item.get("name"):
                continue
            vname = str(item["name"])
            variants[vname] = AssemblyVariant(
                name=vname,
                rel_path=rel_path,
                dnp_designators={str(d) for d in item.get("dnp", [])},
                value_overrides={
                    str(k): str(v) for k, v in item.get("value_overrides", {}).items()
                },
                lcsc_overrides={
                    str(k): str(v) for k, v in item.get("lcsc_overrides", {}).items()
                },
            )
    return variants


def parse_eprj3_project(
    project_path: str | Path,
    profile: str | None = None,
) -> Eprj3Project:
    """Parse an EasyEDA Pro .eprj3 folder (or direct path to <Name>.eprj3 index file)."""
    path = Path(project_path).resolve()
    if path.is_file() and path.suffix == ".eprj3":
        root_dir = path.parent
        index_files = [path]
    else:
        root_dir = path
        index_files = sorted(root_dir.glob("*.eprj3"))

    findings: list[CheckFinding] = []
    metadata: dict[str, Any] = {}
    project_name = root_dir.name
    index_rel = ""

    if index_files:
        idx_path = index_files[0]
        index_rel = idx_path.relative_to(root_dir).as_posix()
        try:
            metadata = json.loads(idx_path.read_text(encoding="utf-8"))
            project_name = str(metadata.get("name", idx_path.stem))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(
                CheckFinding(
                    rule_id="SCHEMA-006",
                    severity="ERROR",
                    category="SCHEMA",
                    file=index_rel,
                    message=f"Invalid .eprj3 index metadata JSON: {exc}",
                    suggestion="Ensure <ProjectName>.eprj3 contains valid UTF-8 JSON.",
                )
            )
    elif (root_dir / "project.json").exists():
        idx_path = root_dir / "project.json"
        index_rel = "project.json"
        try:
            metadata = json.loads(idx_path.read_text(encoding="utf-8"))
            project_name = str(metadata.get("name", root_dir.name))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(
                CheckFinding(
                    rule_id="SCHEMA-006",
                    severity="ERROR",
                    category="SCHEMA",
                    file=index_rel,
                    message=f"Invalid project.json metadata: {exc}",
                )
            )
    else:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-006",
                severity="ERROR",
                category="SCHEMA",
                file=".",
                message="Missing root '<ProjectName>.eprj3' index file (and no project.json fallback).",
                suggestion="Verify this directory is a valid EasyEDA Pro .eprj3 project folder.",
            )
        )

    effective_profile = profile or str(metadata.get("process_profile", "jlc-2layer-standard"))
    if effective_profile not in JLC_PROCESS_PROFILES:
        effective_profile = "jlc-2layer-standard"
    rules = get_process_profile(effective_profile)

    schematics: list[SchematicPage] = []
    pcbs: list[PcbDocument] = []
    variants: dict[str, AssemblyVariant] = {}
    panels: list[str] = []

    # Scan sch/ directory
    sch_dir = root_dir / "sch"
    if sch_dir.is_dir():
        for ecfg_file in sorted(sch_dir.rglob("*.ecfg")):
            if profile is None:
                _apply_ecfg_rules(
                    ecfg_file, ecfg_file.relative_to(root_dir).as_posix(), rules, findings
                )
        for evar_file in sorted(sch_dir.rglob("*.evar")):
            variants.update(
                _parse_evar_file(
                    evar_file, evar_file.relative_to(root_dir).as_posix(), findings
                )
            )
        for esch_file in sorted(sch_dir.rglob("*.esch2")):
            rel = esch_file.relative_to(root_dir).as_posix()
            recs, rec_findings = parse_log_file(esch_file, rel)
            findings.extend(rec_findings)
            group = esch_file.parent.name if esch_file.parent != sch_dir else "default"
            schematics.append(_build_schematic_page(esch_file.stem, group, rel, recs))

    # Scan pcb/ directory
    pcb_dir = root_dir / "pcb"
    if pcb_dir.is_dir():
        for epcb_file in sorted(pcb_dir.rglob("*.epcb2")):
            rel = epcb_file.relative_to(root_dir).as_posix()
            recs, rec_findings = parse_log_file(epcb_file, rel)
            findings.extend(rec_findings)
            pcbs.append(_build_pcb_document(epcb_file.stem, rel, recs))

    # Scan panel/ directory
    panel_dir = root_dir / "panel"
    if panel_dir.is_dir():
        for epan_file in sorted(panel_dir.rglob("*.epan2")):
            panels.append(epan_file.relative_to(root_dir).as_posix())

    if not schematics:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-007",
                severity="WARNING",
                category="SCHEMA",
                file="sch/",
                message="No .esch2 schematic sheets found in project.",
                suggestion="Add at least one schematic sheet under sch/<SheetGroup>/<Page>.esch2.",
            )
        )
    if not pcbs:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-008",
                severity="WARNING",
                category="SCHEMA",
                file="pcb/",
                message="No .epcb2 PCB documents found in project.",
                suggestion="Convert schematic to PCB under pcb/<BoardName>.epcb2 before DFM verification.",
            )
        )

    return Eprj3Project(
        root_dir=str(root_dir),
        project_name=project_name,
        index_file=index_rel,
        metadata=metadata,
        schematics=schematics,
        pcbs=pcbs,
        rules=rules,
        variants=variants,
        panels=panels,
        parse_findings=findings,
    )
