"""Parser and serializer for EasyEDA Pro (.eprj3) folder projects and || log-documents.

Supports BOTH:
1. Authentic EasyEDA Pro V4.1.126+ / V4.1.128 multi-section || log-document syntax:
   - Trailing `|` (`{outer}||{inner}|`) and deleted tombstones (`{outer}|||`)
   - Multi-section `DOCHEAD` (`SYMBOL` / `FOOTPRINT` / `SCH` / `PCB`) without `outer["id"]`
   - Native `.esch2` child `ATTR` (`parentId`), `WIRE` + `LINE` (`lineGroup`) + `NET` `ATTR`
   - Native `.epcb2` `COMPONENT` + `ATTR`, `PAD_NET`, `LINE`/`VIA`/`POLY(layerId=48)` in `mil` (`* 0.0254` mm)
   - Native `.ecfg` `DOCHEAD` + `META` `||` log-document files
2. Simplified unit-test / portable JSON-sequence syntax (`{outer} || {inner}` in `mm`).
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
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

MIL_TO_MM = 0.0254

EASYEDA_LAYER_MAP: dict[int, str] = {
    1: "TopLayer",
    2: "BottomLayer",
    3: "TopSilkLayer",
    4: "BottomSilkLayer",
    15: "InnerLayer1",
    16: "InnerLayer2",
    17: "InnerLayer3",
    18: "InnerLayer4",
    48: "BoardOutline",
}
COPPER_LAYER_IDS = {1, 2, 15, 16, 17, 18, 19, 20}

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
    """Parse an EasyEDA Pro .esch2 / .epcb2 / .ecfg / .epan2 log-document file.

    Handles:
      - Native V4.1.126+ `{outer}||{inner}|` (trailing pipe)
      - Deleted tombstones `{outer}|||` (empty inner)
      - `DOCHEAD` records omitting `"id"` in `outer` (tracks `section_uuid`)
      - Simplified `{outer} || {inner}` and single-JSON-object lines
      - Malformed lines produce `SCHEMA-001`..`SCHEMA-003` findings without crashing.
    """
    records: list[LogRecord] = []
    findings: list[CheckFinding] = []
    current_section_uuid = ""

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

        is_tombstone = False
        has_trailing_pipe = False

        if "||" in stripped:
            parts = stripped.split("||", 1)
            outer_raw = parts[0].strip()
            inner_raw = parts[1].strip()

            if inner_raw == "|":
                # Native EasyEDA Pro deleted tombstone: {outer}|||
                is_tombstone = True
                has_trailing_pipe = True
                inner: dict[str, Any] = {}
                try:
                    outer = json.loads(outer_raw)
                except json.JSONDecodeError as exc:
                    findings.append(
                        CheckFinding(
                            rule_id="SCHEMA-001",
                            severity="ERROR",
                            category="SCHEMA",
                            file=rel_path,
                            message=f"Malformed ||| tombstone outer JSON at line {line_no}: {exc}",
                            suggestion="Repair outer JSON metadata before '|||'.",
                        )
                    )
                    continue
            else:
                if inner_raw.endswith("|"):
                    has_trailing_pipe = True
                    inner_raw = inner_raw[:-1].strip()
                if not inner_raw:
                    is_tombstone = True
                    inner = {}
                    try:
                        outer = json.loads(outer_raw)
                    except json.JSONDecodeError as exc:
                        findings.append(
                            CheckFinding(
                                rule_id="SCHEMA-001",
                                severity="ERROR",
                                category="SCHEMA",
                                file=rel_path,
                                message=f"Malformed || outer JSON at line {line_no}: {exc}",
                                suggestion="Repair JSON syntax on outer side of '||'.",
                            )
                        )
                        continue
                else:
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
                        suggestion="Restore EasyEDA Pro '{outer}||{inner}|' record syntax.",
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

        rec_type = str(outer.get("type", "")).strip().upper()
        rec_id = str(outer.get("id", "")).strip()

        if rec_type == "DOCHEAD":
            sec_uuid = str(inner.get("uuid", "")).strip() or f"sec-{line_no}"
            current_section_uuid = sec_uuid
            if not rec_id:
                rec_id = f"__DOCHEAD__:{sec_uuid}"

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
                record_type=rec_type,
                record_id=rec_id,
                ticket=ticket,
                outer=outer,
                inner=inner,
                source_file=rel_path,
                section_uuid=current_section_uuid,
                is_tombstone=is_tombstone,
                has_trailing_pipe=has_trailing_pipe,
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


def _transform_point(
    lx: float, ly: float, cx: float, cy: float, rotation_deg: float
) -> tuple[float, float]:
    rad = math.radians(rotation_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    rx = lx * cos_a - ly * sin_a
    ry = lx * sin_a + ly * cos_a
    return (cx + rx, cy + ry)


def _point_on_segment(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float, tol: float = 1.5
) -> bool:
    dx, dy = x2 - x1, y2 - y1
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-9:
        return math.hypot(px - x1, py - y1) <= tol
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)) <= tol


def _build_schematic_page(
    name: str, group: str, rel_path: str, records: list[LogRecord]
) -> SchematicPage:
    page = SchematicPage(name=name, group=group, rel_path=rel_path, records=records)

    # Identify DOCHEAD sections (SYMBOL vs SCH)
    section_doc_type: dict[str, str] = {}
    for rec in records:
        if rec.record_type == "DOCHEAD":
            section_doc_type[rec.section_uuid] = str(rec.inner.get("docType", "")).upper()

    is_native_multi_section = any(dt in ("SCH", "SYMBOL") for dt in section_doc_type.values())

    # Collect embedded SYMBOL templates (partId -> list of pin templates)
    symbol_pins_by_part: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if is_native_multi_section:
        part_id_by_section: dict[str, str] = {}
        for rec in records:
            if rec.is_tombstone:
                continue
            if section_doc_type.get(rec.section_uuid) == "SYMBOL":
                if rec.record_type == "PART":
                    pid = str(rec.inner.get("partId", rec.inner.get("name", rec.record_id))).strip()
                    if pid:
                        part_id_by_section[rec.section_uuid] = pid
        for rec in records:
            if rec.is_tombstone:
                continue
            if section_doc_type.get(rec.section_uuid) == "SYMBOL" and rec.record_type == "PIN":
                pid = part_id_by_section.get(rec.section_uuid) or rec.section_uuid
                symbol_pins_by_part[pid].append(
                    {
                        "id": rec.record_id,
                        "number": str(rec.inner.get("num", rec.inner.get("number", ""))),
                        "name": str(rec.inner.get("name", rec.inner.get("pinName", ""))),
                        "type": str(rec.inner.get("electric", rec.inner.get("type", "PASSIVE"))).upper(),
                        "x": _as_float(rec.inner.get("x", rec.inner.get("startX", 0.0))),
                        "y": _as_float(rec.inner.get("y", rec.inner.get("startY", 0.0))),
                    }
                )

    # Collect child ATTR records keyed by (section_uuid, parentId)
    attrs_by_parent: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    for rec in records:
        if rec.is_tombstone:
            continue
        if is_native_multi_section and section_doc_type.get(rec.section_uuid) == "SYMBOL":
            continue
        if rec.record_type == "ATTR":
            parent_id = str(rec.inner.get("parentId", "")).strip()
            key = str(rec.inner.get("key", "")).strip()
            val = rec.inner.get("value", "")
            if parent_id and key:
                attrs_by_parent[(rec.section_uuid, parent_id)][key] = str(val).strip()

    # Collect native WIRE + LINE(lineGroup) + NET ATTR
    wire_lines_by_group: dict[tuple[str, str], list[tuple[tuple[float, float], tuple[float, float]]]] = defaultdict(list)
    for rec in records:
        if rec.is_tombstone:
            continue
        if is_native_multi_section and section_doc_type.get(rec.section_uuid) == "SYMBOL":
            continue
        if rec.record_type == "LINE" and rec.inner.get("lineGroup"):
            lg = str(rec.inner["lineGroup"]).strip()
            p1 = (_as_float(rec.inner.get("startX", 0.0)), _as_float(rec.inner.get("startY", 0.0)))
            p2 = (_as_float(rec.inner.get("endX", 0.0)), _as_float(rec.inner.get("endY", 0.0)))
            wire_lines_by_group[(rec.section_uuid, lg)].append((p1, p2))

    comp_by_id: dict[str, SchematicComponent] = {}
    comp_by_des: dict[str, SchematicComponent] = {}

    for rec in records:
        if rec.is_tombstone:
            continue
        if is_native_multi_section and section_doc_type.get(rec.section_uuid) == "SYMBOL":
            continue
        data = rec.inner

        if rec.record_type in ("COMPONENT", "PART", "SYMBOL"):
            child_attrs = attrs_by_parent.get((rec.section_uuid, rec.record_id), {})
            inline_attrs = data.get("attrs", {}) if isinstance(data.get("attrs"), dict) else {}

            des = (
                str(data.get("designator", "")).strip()
                or child_attrs.get("Designator", "")
                or str(inline_attrs.get("Designator", "")).strip()
            )
            value = (
                str(data.get("value", "")).strip()
                or child_attrs.get("Value", "")
                or child_attrs.get("Name", "")
                or str(inline_attrs.get("Value", inline_attrs.get("Name", ""))).strip()
            )
            footprint = (
                str(data.get("footprint", "")).strip()
                or child_attrs.get("Footprint", "")
                or str(inline_attrs.get("Footprint", "")).strip()
            )
            lcsc_part = (
                str(data.get("lcsc_part", data.get("supplier_part", ""))).strip()
                or child_attrs.get("Supplier Part", "")
                or child_attrs.get("LCSC Part Name", "")
                or str(inline_attrs.get("Supplier Part", "")).strip()
            )
            manufacturer = (
                str(data.get("manufacturer", "")).strip()
                or child_attrs.get("Manufacturer", "")
                or str(inline_attrs.get("Manufacturer", "")).strip()
            )
            mpn = (
                str(data.get("mpn", "")).strip()
                or child_attrs.get("Manufacturer Part", "")
                or str(inline_attrs.get("Manufacturer Part", "")).strip()
            )
            add_bom = child_attrs.get("Add into BOM", str(inline_attrs.get("Add into BOM", "yes"))).strip().lower()
            dnp = bool(data.get("dnp", False)) or (add_bom in ("no", "false", "0"))
            cx = _as_float(data.get("x", 0.0))
            cy = _as_float(data.get("y", 0.0))
            rot = _as_float(data.get("rotation", data.get("angle", 0.0)))

            comp = SchematicComponent(
                record_id=rec.record_id,
                designator=des,
                value=value,
                footprint=footprint,
                lcsc_part=lcsc_part,
                manufacturer=manufacturer,
                mpn=mpn,
                dnp=dnp,
                is_ic=bool(data.get("is_ic", des.upper().startswith("U"))),
                x=cx,
                y=cy,
                source_file=rel_path,
                attributes={**inline_attrs, **child_attrs, **data},
            )

            # Inline pins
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
                            x=_as_float(pin_raw.get("x", cx)),
                            y=_as_float(pin_raw.get("y", cy)),
                            net=str(pin_raw.get("net", "")).strip(),
                        )
                    )

            # Instantiate pins from embedded SYMBOL section if partId matches
            part_id = str(data.get("partId", "")).strip()
            if not comp.pins and part_id and part_id in symbol_pins_by_part:
                for p_tpl in symbol_pins_by_part[part_id]:
                    px, py = _transform_point(p_tpl["x"], p_tpl["y"], cx, cy, rot)
                    comp.pins.append(
                        SchematicPin(
                            pin_id=f"{rec.record_id}:{p_tpl['id']}",
                            component_id=rec.record_id,
                            designator=des,
                            pin_number=p_tpl["number"],
                            pin_name=p_tpl["name"],
                            pin_type=p_tpl["type"],
                            x=px,
                            y=py,
                            net="",
                        )
                    )

            page.components.append(comp)
            comp_by_id[rec.record_id] = comp
            if des:
                comp_by_des[des] = comp

        elif rec.record_type == "WIRE":
            child_attrs = attrs_by_parent.get((rec.section_uuid, rec.record_id), {})
            net = str(data.get("net", "")).strip() or child_attrs.get("NET", "")
            pts = _parse_points(data.get("points", []))
            if not pts and all(k in data for k in ("x1", "y1", "x2", "y2")):
                pts = [
                    (_as_float(data["x1"]), _as_float(data["y1"])),
                    (_as_float(data["x2"]), _as_float(data["y2"])),
                ]
            if not pts:
                segs = wire_lines_by_group.get((rec.section_uuid, rec.record_id), [])
                for p1, p2 in segs:
                    page.wires.append(
                        SchematicWire(
                            record_id=rec.record_id,
                            net=net,
                            points=[p1, p2],
                            source_file=rel_path,
                        )
                    )
            else:
                page.wires.append(
                    SchematicWire(
                        record_id=rec.record_id,
                        net=net,
                        points=pts,
                        source_file=rel_path,
                    )
                )

        elif rec.record_type in ("NETLABEL", "NET_LABEL", "POWER", "PORT"):
            child_attrs = attrs_by_parent.get((rec.section_uuid, rec.record_id), {})
            is_power = rec.record_type == "POWER" or bool(data.get("is_power", False))
            is_port = rec.record_type == "PORT" or bool(data.get("is_port", False))
            net = (
                str(data.get("net", data.get("name", ""))).strip()
                or child_attrs.get("NET", "")
                or child_attrs.get("Name", "")
            )
            page.net_labels.append(
                NetLabel(
                    record_id=rec.record_id,
                    net=net,
                    x=_as_float(data.get("x", 0.0)),
                    y=_as_float(data.get("y", 0.0)),
                    is_power=is_power,
                    is_port=is_port,
                    source_file=rel_path,
                )
            )

    # Second pass for standalone PIN records in SCH section
    for rec in records:
        if rec.is_tombstone or rec.record_type != "PIN":
            continue
        if is_native_multi_section and section_doc_type.get(rec.section_uuid) == "SYMBOL":
            continue
        data = rec.inner
        cid = str(data.get("component_id", data.get("parentId", ""))).strip()
        des = str(data.get("designator", "")).strip()
        parent = comp_by_id.get(cid) or comp_by_des.get(des)
        pin = SchematicPin(
            pin_id=rec.record_id,
            component_id=cid or (parent.record_id if parent else ""),
            designator=des or (parent.designator if parent else ""),
            pin_number=str(data.get("number", data.get("num", ""))),
            pin_name=str(data.get("name", "")),
            pin_type=str(data.get("type", data.get("electric", "PASSIVE"))).upper(),
            x=_as_float(data.get("x", 0.0)),
            y=_as_float(data.get("y", 0.0)),
            net=str(data.get("net", "")).strip(),
        )
        if parent is not None:
            parent.pins.append(pin)

    # Resolve native schematic pin -> wire net connectivity by geometric touch
    if page.wires:
        for comp in page.components:
            for pin in comp.pins:
                if pin.net:
                    continue
                for wire in page.wires:
                    if not wire.net:
                        continue
                    for idx in range(len(wire.points) - 1):
                        x1, y1 = wire.points[idx]
                        x2, y2 = wire.points[idx + 1]
                        if _point_on_segment(pin.x, pin.y, x1, y1, x2, y2, tol=1.5):
                            pin.net = wire.net
                            break
                    if pin.net:
                        break

    return page


def _layer_id_to_name(layer_id: Any, default: str = "TopLayer") -> str:
    try:
        lid = int(layer_id)
        return EASYEDA_LAYER_MAP.get(lid, f"Layer{lid}")
    except (TypeError, ValueError):
        return str(layer_id or default)


def _extract_poly_coords_mil(path_list: Any) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    if not isinstance(path_list, list):
        return pts
    i = 0
    while i < len(path_list):
        item = path_list[i]
        if isinstance(item, str):
            i += 1
            continue
        if i + 1 < len(path_list) and isinstance(path_list[i + 1], (int, float)):
            pts.append((float(item), float(path_list[i + 1])))
            i += 2
        else:
            i += 1
    return pts


def _build_pcb_document(name: str, rel_path: str, records: list[LogRecord]) -> PcbDocument:
    pcb = PcbDocument(name=name, rel_path=rel_path, records=records)

    section_doc_type: dict[str, str] = {}
    for rec in records:
        if rec.record_type == "DOCHEAD":
            section_doc_type[rec.section_uuid] = str(rec.inner.get("docType", "")).upper()

    is_native_pcb = any(dt in ("PCB", "FOOTPRINT", "SYMBOL") for dt in section_doc_type.values())

    # Embedded footprint pad templates (partId -> list of pad specs in mil)
    fp_pads_by_part: dict[str, list[dict[str, Any]]] = defaultdict(list)
    if is_native_pcb:
        part_id_by_section: dict[str, str] = {}
        for rec in records:
            if rec.is_tombstone:
                continue
            if section_doc_type.get(rec.section_uuid) in ("SYMBOL", "FOOTPRINT"):
                if rec.record_type == "PART":
                    pid = str(rec.inner.get("partId", rec.inner.get("name", rec.record_id))).strip()
                    if pid:
                        part_id_by_section[rec.section_uuid] = pid
        for rec in records:
            if rec.is_tombstone:
                continue
            if section_doc_type.get(rec.section_uuid) in ("SYMBOL", "FOOTPRINT") and rec.record_type == "PAD":
                pid = part_id_by_section.get(rec.section_uuid) or rec.section_uuid
                def_pad = rec.inner.get("defaultPad", {}) if isinstance(rec.inner.get("defaultPad"), dict) else {}
                fp_pads_by_part[pid].append(
                    {
                        "id": rec.record_id,
                        "number": str(rec.inner.get("num", rec.inner.get("number", ""))),
                        "layer": _layer_id_to_name(rec.inner.get("layerId", 1)),
                        "x_mil": _as_float(rec.inner.get("centerX", rec.inner.get("x", 0.0))),
                        "y_mil": _as_float(rec.inner.get("centerY", rec.inner.get("y", 0.0))),
                        "w_mil": _as_float(def_pad.get("width", rec.inner.get("width", 30.0))),
                        "h_mil": _as_float(def_pad.get("height", rec.inner.get("height", 30.0))),
                        "hole_mil": _as_float(rec.inner.get("hole", 0.0)),
                    }
                )

    # Child ATTR records in PCB section
    attrs_by_parent: dict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    for rec in records:
        if rec.is_tombstone:
            continue
        if is_native_pcb and section_doc_type.get(rec.section_uuid) in ("SYMBOL", "FOOTPRINT"):
            continue
        if rec.record_type == "ATTR":
            parent_id = str(rec.inner.get("parentId", "")).strip()
            key = str(rec.inner.get("key", "")).strip()
            if parent_id and key:
                attrs_by_parent[(rec.section_uuid, parent_id)][key] = str(rec.inner.get("value", "")).strip()

    fp_by_des: dict[str, PcbFootprint] = {}
    fp_by_id: dict[str, PcbFootprint] = {}
    outline_pts_mm: list[tuple[float, float]] = []

    for rec in records:
        if rec.is_tombstone:
            continue
        if is_native_pcb and section_doc_type.get(rec.section_uuid) in ("SYMBOL", "FOOTPRINT"):
            continue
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
        elif rec.record_type == "POLY" and int(_as_float(data.get("layerId", 0))) == 48:
            for mx, my in _extract_poly_coords_mil(data.get("path", [])):
                outline_pts_mm.append((mx * MIL_TO_MM, my * MIL_TO_MM))
        elif rec.record_type == "LINE":
            layer_id = int(_as_float(data.get("layerId", 1)))
            if layer_id == 48:
                outline_pts_mm.append((_as_float(data.get("startX", 0.0)) * MIL_TO_MM, _as_float(data.get("startY", 0.0)) * MIL_TO_MM))
                outline_pts_mm.append((_as_float(data.get("endX", 0.0)) * MIL_TO_MM, _as_float(data.get("endY", 0.0)) * MIL_TO_MM))
            elif layer_id in COPPER_LAYER_IDS:
                width_mm = (
                    _as_float(data["width_mm"])
                    if "width_mm" in data
                    else _as_float(data.get("width", 10.0)) * MIL_TO_MM
                )
                scale = 1.0 if "width_mm" in data else MIL_TO_MM
                p1 = (_as_float(data.get("startX", 0.0)) * scale, _as_float(data.get("startY", 0.0)) * scale)
                p2 = (_as_float(data.get("endX", 0.0)) * scale, _as_float(data.get("endY", 0.0)) * scale)
                pcb.tracks.append(
                    PcbTrack(
                        record_id=rec.record_id,
                        net=str(data.get("netName", data.get("net", ""))).strip(),
                        layer=_layer_id_to_name(layer_id),
                        width_mm=width_mm,
                        points=[p1, p2],
                        source_file=rel_path,
                    )
                )
        elif rec.record_type in ("FOOTPRINT", "COMPONENT", "PCB_COMPONENT"):
            child_attrs = attrs_by_parent.get((rec.section_uuid, rec.record_id), {})
            inline_attrs = data.get("attrs", {}) if isinstance(data.get("attrs"), dict) else {}
            des = (
                str(data.get("designator", "")).strip()
                or child_attrs.get("Designator", "")
                or str(inline_attrs.get("Designator", "")).strip()
            )
            fp_name = (
                str(data.get("footprint", "")).strip()
                or child_attrs.get("Footprint", "")
                or str(inline_attrs.get("Footprint", "")).strip()
            )
            if not fp_name and inline_attrs.get("DeviceName"):
                dev_raw = inline_attrs["DeviceName"]
                if isinstance(dev_raw, str):
                    try:
                        dev_obj = json.loads(dev_raw)
                        fp_name = str(dev_obj.get("Footprint", dev_obj.get("footprint", ""))).strip()
                    except json.JSONDecodeError:
                        pass
            layer = (
                str(data.get("layer", "")).strip()
                if "layer" in data
                else _layer_id_to_name(data.get("layerId", 1))
            )
            scale = MIL_TO_MM if (is_native_pcb and "layerId" in data and "pads" not in data) else 1.0
            cx = _as_float(data.get("x", 0.0)) * scale
            cy = _as_float(data.get("y", 0.0)) * scale
            rot = _as_float(data.get("rotation", data.get("angle", 0.0)))

            fp = PcbFootprint(
                record_id=rec.record_id,
                designator=des,
                footprint=fp_name,
                layer=layer,
                x=cx,
                y=cy,
                rotation=rot,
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
            # Instantiate native footprint pads from embedded FOOTPRINT/SYMBOL section
            part_id = str(data.get("partId", "")).strip()
            if not fp.pads and part_id and part_id in fp_pads_by_part:
                for p_tpl in fp_pads_by_part[part_id]:
                    px, py = _transform_point(
                        p_tpl["x_mil"] * MIL_TO_MM, p_tpl["y_mil"] * MIL_TO_MM, cx, cy, rot
                    )
                    fp.pads.append(
                        PcbPad(
                            pad_id=f"{rec.record_id}:{p_tpl['id']}",
                            component_designator=des,
                            pad_number=p_tpl["number"],
                            net="",
                            layer=p_tpl["layer"],
                            x=px,
                            y=py,
                            width_mm=p_tpl["w_mil"] * MIL_TO_MM,
                            height_mm=p_tpl["h_mil"] * MIL_TO_MM,
                            drill_mm=p_tpl["hole_mil"] * MIL_TO_MM,
                        )
                    )

            pcb.footprints.append(fp)
            fp_by_id[rec.record_id] = fp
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
                    net=str(data.get("net", data.get("netName", ""))).strip(),
                    layer=str(data.get("layer", "TopLayer")).strip(),
                    width_mm=_as_float(data.get("width_mm", 0.254)),
                    points=pts,
                    source_file=rel_path,
                )
            )

        elif rec.record_type == "VIA":
            if "drill_mm" in data or "diameter_mm" in data:
                vx = _as_float(data.get("x", 0.0))
                vy = _as_float(data.get("y", 0.0))
                drill_mm = _as_float(data.get("drill_mm", 0.30))
                diam_mm = _as_float(data.get("diameter_mm", 0.60))
            else:
                vx = _as_float(data.get("centerX", data.get("x", 0.0))) * MIL_TO_MM
                vy = _as_float(data.get("centerY", data.get("y", 0.0))) * MIL_TO_MM
                drill_mm = _as_float(data.get("holeDiameter", 11.811)) * MIL_TO_MM
                diam_mm = _as_float(data.get("viaDiameter", 23.622)) * MIL_TO_MM
            pcb.vias.append(
                PcbVia(
                    record_id=rec.record_id,
                    net=str(data.get("net", data.get("netName", ""))).strip(),
                    x=vx,
                    y=vy,
                    drill_mm=drill_mm,
                    diameter_mm=diam_mm,
                    source_file=rel_path,
                )
            )

    # Standalone PAD and native PAD_NET records
    for rec in records:
        if rec.is_tombstone:
            continue
        if is_native_pcb and section_doc_type.get(rec.section_uuid) in ("SYMBOL", "FOOTPRINT"):
            continue
        data = rec.inner
        if rec.record_type == "PAD":
            des = str(data.get("designator", "")).strip()
            pad = PcbPad(
                pad_id=rec.record_id,
                component_designator=des,
                pad_number=str(data.get("number", data.get("num", ""))),
                net=str(data.get("net", data.get("netName", ""))).strip(),
                layer=str(data.get("layer", "TopLayer")).strip(),
                x=_as_float(data.get("x", 0.0)),
                y=_as_float(data.get("y", 0.0)),
                width_mm=_as_float(data.get("width_mm", 0.8)),
                height_mm=_as_float(data.get("height_mm", 0.8)),
                drill_mm=_as_float(data.get("drill_mm", 0.0)),
            )
            if des in fp_by_des:
                fp_by_des[des].pads.append(pad)
        elif rec.record_type == "PAD_NET":
            # Native EasyEDA Pro: id = '["PAD_NET","<comp_id>","<pad_num>","<pad_id>"]', inner = {"padNet":"GND"}
            pad_net = str(data.get("padNet", data.get("net", ""))).strip()
            try:
                key_arr = json.loads(rec.record_id)
            except json.JSONDecodeError:
                key_arr = []
            if isinstance(key_arr, list) and len(key_arr) >= 3:
                comp_id = str(key_arr[1])
                pad_num = str(key_arr[2])
                fp = fp_by_id.get(comp_id)
                if fp is not None:
                    matched = False
                    for p in fp.pads:
                        if p.pad_number == pad_num:
                            p.net = pad_net
                            matched = True
                    if not matched:
                        fp.pads.append(
                            PcbPad(
                                pad_id=rec.record_id,
                                component_designator=fp.designator,
                                pad_number=pad_num,
                                net=pad_net,
                                layer=fp.layer,
                                x=fp.x,
                                y=fp.y,
                                width_mm=0.6,
                                height_mm=0.6,
                            )
                        )

    if pcb.outline is None and outline_pts_mm:
        xs = [p[0] for p in outline_pts_mm]
        ys = [p[1] for p in outline_pts_mm]
        pcb.outline = PcbBoardOutline(min_x=min(xs), min_y=min(ys), max_x=max(xs), max_y=max(ys))

    return pcb


def _apply_ecfg_rules(
    ecfg_path: Path, rel_path: str, rules: DesignRules, findings: list[CheckFinding]
) -> None:
    try:
        raw_text = ecfg_path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        findings.append(
            CheckFinding(
                rule_id="SCHEMA-004",
                severity="WARNING",
                category="SCHEMA",
                file=rel_path,
                message=f"Unable to read .ecfg file: {exc}",
            )
        )
        return

    if not raw_text:
        return

    # Support native EasyEDA Pro V4.1.126+ || log-document .ecfg (DOCHEAD + META)
    if "||" in raw_text:
        recs, ecfg_findings = parse_log_file(ecfg_path, rel_path)
        findings.extend(ecfg_findings)
        for rec in recs:
            if rec.is_tombstone:
                continue
            rule_map = rec.inner.get("rules", rec.inner)
            if isinstance(rule_map, dict):
                _merge_rule_dict(rule_map, rules)
        return

    # Support plain JSON dict .ecfg
    try:
        cfg = json.loads(raw_text)
    except json.JSONDecodeError as exc:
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
    if isinstance(cfg, dict):
        rule_map = cfg.get("rules", cfg)
        if isinstance(rule_map, dict):
            _merge_rule_dict(rule_map, rules)


def _merge_rule_dict(rule_map: dict[str, Any], rules: DesignRules) -> None:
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
