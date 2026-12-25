"""Deterministic ERC, SCH-PCB SYNC, JLCPCB DFM geometry, and BOM verification engine."""

from __future__ import annotations

import csv
import io
import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from .models import (
    AssemblyVariant,
    CheckFinding,
    DesignRules,
    Eprj3Project,
    PcbDocument,
    PcbFootprint,
    PcbPad,
    PcbTrack,
    SchematicComponent,
    SchematicPin,
)

LCSC_CODE_RE = re.compile(r"^C\d{4,}$")
POWER_NET_PATTERNS = (
    "GND",
    "AGND",
    "DGND",
    "PGND",
    "VCC",
    "VDD",
    "VBUS",
    "VBAT",
    "VIN",
    "3V3",
    "3.3V",
    "5V",
    "12V",
    "24V",
    "1V8",
    "1.8V",
)
GND_NET_NAMES = {"GND", "AGND", "DGND", "PGND", "VSS"}
POSITIVE_RAIL_PREFIXES = ("VCC", "VDD", "VBUS", "VBAT", "VIN", "3V3", "3.3V", "5V", "12V", "24V", "1V8")


def _is_power_net(net: str) -> bool:
    u = net.upper().strip()
    if not u:
        return False
    return any(u == pat or u.startswith(pat + "_") or u.endswith("_" + pat) for pat in POWER_NET_PATTERNS)


def _is_gnd_net(net: str) -> bool:
    return net.upper().strip() in GND_NET_NAMES


def _is_positive_rail(net: str) -> bool:
    u = net.upper().strip()
    if u in GND_NET_NAMES:
        return False
    return any(u == p or u.startswith(p + "_") or u.startswith("+" + p) for p in POSITIVE_RAIL_PREFIXES)


# ---------------------------------------------------------------------------
# Exact 2D PCB Computational Geometry Helpers
# ---------------------------------------------------------------------------


def point_to_segment_distance(
    px: float, py: float, x1: float, y1: float, x2: float, y2: float
) -> float:
    dx, dy = x2 - x1, y2 - y1
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-12:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / seg_len_sq))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return math.hypot(px - proj_x, py - proj_y)


def _orientation(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> float:
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)


def _on_segment(ax: float, ay: float, bx: float, by: float, cx: float, cy: float) -> bool:
    return (
        min(ax, bx) - 1e-9 <= cx <= max(ax, bx) + 1e-9
        and min(ay, by) - 1e-9 <= cy <= max(ay, by) + 1e-9
    )


def segments_intersect(
    ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float
) -> bool:
    o1 = _orientation(ax, ay, bx, by, cx, cy)
    o2 = _orientation(ax, ay, bx, by, dx, dy)
    o3 = _orientation(cx, cy, dx, dy, ax, ay)
    o4 = _orientation(cx, cy, dx, dy, bx, by)

    if (o1 > 1e-9 and o2 < -1e-9 or o1 < -1e-9 and o2 > 1e-9) and (
        o3 > 1e-9 and o4 < -1e-9 or o3 < -1e-9 and o4 > 1e-9
    ):
        return True
    if abs(o1) <= 1e-9 and _on_segment(ax, ay, bx, by, cx, cy):
        return True
    if abs(o2) <= 1e-9 and _on_segment(ax, ay, bx, by, dx, dy):
        return True
    if abs(o3) <= 1e-9 and _on_segment(cx, cy, dx, dy, ax, ay):
        return True
    if abs(o4) <= 1e-9 and _on_segment(cx, cy, dx, dy, bx, by):
        return True
    return False


def segment_to_segment_distance(
    ax: float, ay: float, bx: float, by: float, cx: float, cy: float, dx: float, dy: float
) -> float:
    if segments_intersect(ax, ay, bx, by, cx, cy, dx, dy):
        return 0.0
    return min(
        point_to_segment_distance(ax, ay, cx, cy, dx, dy),
        point_to_segment_distance(bx, by, cx, cy, dx, dy),
        point_to_segment_distance(cx, cy, ax, ay, bx, by),
        point_to_segment_distance(dx, dy, ax, ay, bx, by),
    )


def angle_between_segments_deg(
    v1x: float, v1y: float, v2x: float, v2y: float
) -> float | None:
    """Return interior angle in degrees [0, 180] between two vectors meeting at a vertex."""
    m1 = math.hypot(v1x, v1y)
    m2 = math.hypot(v2x, v2y)
    if m1 <= 1e-9 or m2 <= 1e-9:
        return None
    cos_theta = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (m1 * m2)))
    return math.degrees(math.acos(cos_theta))


# ---------------------------------------------------------------------------
# BOM & Verification Report Structures
# ---------------------------------------------------------------------------


@dataclass
class BomLine:
    value: str
    footprint: str
    lcsc_part: str
    manufacturer: str
    mpn: str
    dnp: bool
    quantity: int
    designators: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "designators": ",".join(self.designators),
            "quantity": self.quantity,
            "value": self.value,
            "footprint": self.footprint,
            "lcsc_part": self.lcsc_part,
            "manufacturer": self.manufacturer,
            "mpn": self.mpn,
            "dnp": self.dnp,
        }


@dataclass
class VerificationReport:
    project_name: str
    root_dir: str
    profile: str
    variant: str | None
    passed: bool
    error_count: int
    warning_count: int
    info_count: int
    summary_by_category: dict[str, dict[str, int]]
    findings: list[CheckFinding]
    bom: list[BomLine]
    rules: DesignRules

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "root_dir": self.root_dir,
            "profile": self.profile,
            "variant": self.variant,
            "passed": self.passed,
            "error_count": self.error_count,
            "warning_count": self.warning_count,
            "info_count": self.info_count,
            "summary_by_category": self.summary_by_category,
            "rules": self.rules.to_dict(),
            "findings": [f.to_dict() for f in self.findings],
            "bom_lines": [b.to_dict() for b in self.bom],
        }


def _effective_component_state(
    comp: SchematicComponent, variant: AssemblyVariant | None
) -> tuple[str, str, bool]:
    val = comp.value
    lcsc = comp.lcsc_part
    dnp = comp.dnp
    if variant is not None:
        if comp.designator in variant.dnp_designators:
            dnp = True
        if comp.designator in variant.value_overrides:
            val = variant.value_overrides[comp.designator]
        if comp.designator in variant.lcsc_overrides:
            lcsc = variant.lcsc_overrides[comp.designator]
    return val, lcsc, dnp


def build_bom(
    project: Eprj3Project, variant_name: str | None = None
) -> tuple[list[BomLine], list[CheckFinding]]:
    findings: list[CheckFinding] = []
    variant = project.variants.get(variant_name) if variant_name else None
    if variant_name and variant is None:
        findings.append(
            CheckFinding(
                rule_id="BOM-003",
                severity="ERROR",
                category="BOM",
                message=f"Requested assembly variant '{variant_name}' not found in project.",
                suggestion=f"Available variants: {', '.join(sorted(project.variants)) or 'none'}.",
            )
        )

    grouped: dict[tuple[str, str, str, bool], list[SchematicComponent]] = defaultdict(list)
    lcsc_specs: dict[str, set[tuple[str, str]]] = defaultdict(set)

    for page in project.schematics:
        for comp in page.components:
            val, lcsc, dnp = _effective_component_state(comp, variant)
            if not dnp:
                if not lcsc:
                    findings.append(
                        CheckFinding(
                            rule_id="BOM-002",
                            severity="WARNING",
                            category="BOM",
                            file=comp.source_file,
                            record_id=comp.record_id,
                            designator=comp.designator,
                            message=f"Component {comp.designator} ({val}) is missing an LCSC/JLCPCB C-code.",
                            suggestion="Add a valid JLCPCB LCSC part code (e.g. C25804) for SMT assembly.",
                        )
                    )
                elif not LCSC_CODE_RE.match(lcsc):
                    findings.append(
                        CheckFinding(
                            rule_id="BOM-002",
                            severity="ERROR",
                            category="BOM",
                            file=comp.source_file,
                            record_id=comp.record_id,
                            designator=comp.designator,
                            measured=lcsc,
                            limit="^C\\d{4,}$",
                            message=f"Component {comp.designator} has invalid LCSC part number '{lcsc}'.",
                            suggestion="Replace with a valid LCSC part number matching ^C\\d{4,}$ (e.g. C1525).",
                        )
                    )
                else:
                    lcsc_specs[lcsc].add((val, comp.footprint))
            grouped[(val, comp.footprint, lcsc, dnp)].append(comp)

    for lcsc, spec_set in sorted(lcsc_specs.items()):
        if len(spec_set) > 1:
            findings.append(
                CheckFinding(
                    rule_id="BOM-002",
                    severity="ERROR",
                    category="BOM",
                    measured=str(sorted(spec_set)),
                    message=f"LCSC part {lcsc} maps to conflicting (value, footprint) specs: {sorted(spec_set)}.",
                    suggestion="Ensure each LCSC part number corresponds to one consistent value and footprint.",
                )
            )

    bom_lines: list[BomLine] = []
    for (val, fp, lcsc, dnp), comps in sorted(grouped.items()):
        designators = sorted(c.designator for c in comps if c.designator)
        first = comps[0]
        bom_lines.append(
            BomLine(
                value=val,
                footprint=fp,
                lcsc_part=lcsc,
                manufacturer=first.manufacturer,
                mpn=first.mpn,
                dnp=dnp,
                quantity=len(comps),
                designators=designators,
            )
        )
    return bom_lines, findings


def export_bom_csv(bom_lines: list[BomLine]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["Comment", "Designator", "Footprint", "LCSC Part #", "Manufacturer", "MPN", "Quantity", "DNP"]
    )
    for line in bom_lines:
        writer.writerow(
            [
                line.value,
                ",".join(line.designators),
                line.footprint,
                line.lcsc_part,
                line.manufacturer,
                line.mpn,
                line.quantity,
                "YES" if line.dnp else "NO",
            ]
        )
    return buf.getvalue()


# ---------------------------------------------------------------------------
# ERC: Schematic Electrical Rule Check
# ---------------------------------------------------------------------------


def _run_erc(project: Eprj3Project, variant: AssemblyVariant | None) -> list[CheckFinding]:
    findings: list[CheckFinding] = []
    designator_seen: dict[str, list[SchematicComponent]] = defaultdict(list)
    net_pins: dict[str, list[SchematicPin]] = defaultdict(list)
    net_has_port: set[str] = set()
    power_nets_on_wire_groups: list[set[str]] = []

    for page in project.schematics:
        for lbl in page.net_labels:
            if lbl.is_port and lbl.net:
                net_has_port.add(lbl.net)

        # Detect shorted power rails on same wire coordinates or explicit short labels
        coord_to_nets: dict[tuple[int, int], set[str]] = defaultdict(set)
        for wire in page.wires:
            for pt in wire.points:
                key = (round(pt[0] * 100), round(pt[1] * 100))
                if wire.net:
                    coord_to_nets[key].add(wire.net)
        for lbl in page.net_labels:
            key = (round(lbl.x * 100), round(lbl.y * 100))
            if lbl.net:
                coord_to_nets[key].add(lbl.net)
        for nets in coord_to_nets.values():
            if len(nets) > 1:
                power_nets_on_wire_groups.append(nets)

        for comp in page.components:
            if comp.designator:
                designator_seen[comp.designator].append(comp)
            _, _, dnp = _effective_component_state(comp, variant)
            if dnp:
                continue
            for pin in comp.pins:
                if pin.pin_type == "NC":
                    continue
                if not pin.net:
                    findings.append(
                        CheckFinding(
                            rule_id="ERC-002",
                            severity="ERROR",
                            category="ERC",
                            file=comp.source_file,
                            record_id=pin.pin_id,
                            designator=comp.designator,
                            message=f"Floating pin {comp.designator}.{pin.pin_number} ({pin.pin_name}, {pin.pin_type}) has no net connection.",
                            suggestion="Connect pin to a net or explicitly mark pin_type='NC' if unused.",
                        )
                    )
                else:
                    net_pins[pin.net].append(pin)

    # ERC-001: Duplicate designators
    for des, comps in sorted(designator_seen.items()):
        if len(comps) > 1:
            findings.append(
                CheckFinding(
                    rule_id="ERC-001",
                    severity="ERROR",
                    category="ERC",
                    file=comps[0].source_file,
                    record_id=comps[1].record_id,
                    designator=des,
                    measured=str(len(comps)),
                    limit="1",
                    message=f"Duplicate component designator '{des}' found {len(comps)} times across schematic.",
                    suggestion="Re-annotate schematic so every component has a unique designator.",
                )
            )

    # ERC-002b: Single-pin dangling net (non-power, no off-sheet port)
    for net, pins in sorted(net_pins.items()):
        if len(pins) == 1 and not _is_power_net(net) and net not in net_has_port:
            p = pins[0]
            findings.append(
                CheckFinding(
                    rule_id="ERC-002",
                    severity="WARNING",
                    category="ERC",
                    designator=p.designator,
                    net=net,
                    message=f"Single-pin net '{net}' only connects to {p.designator}.{p.pin_number} ({p.pin_name}).",
                    suggestion="Verify whether a missing connection or net label typo exists.",
                )
            )

    # ERC-003: Power rail short / multi-driver conflict
    for net_group in power_nets_on_wire_groups:
        has_gnd = any(_is_gnd_net(n) for n in net_group)
        pos_rails = sorted(n for n in net_group if _is_positive_rail(n))
        if has_gnd and pos_rails:
            findings.append(
                CheckFinding(
                    rule_id="ERC-003",
                    severity="ERROR",
                    category="ERC",
                    net=",".join(sorted(net_group)),
                    message=f"Direct power-to-ground short detected between {sorted(net_group)} at shared schematic junction.",
                    suggestion="Separate power rail and ground nets immediately before PCB layout.",
                )
            )
        elif len(pos_rails) >= 2:
            findings.append(
                CheckFinding(
                    rule_id="ERC-003",
                    severity="ERROR",
                    category="ERC",
                    net=",".join(pos_rails),
                    message=f"Conflicting positive power rails directly tied together: {pos_rails}.",
                    suggestion="Use a regulator, diode OR-ing, or jumper instead of shorting two power rails.",
                )
            )

    for net, pins in sorted(net_pins.items()):
        power_outs = [p for p in pins if p.pin_type == "POWER_OUT"]
        if len(power_outs) >= 2:
            drivers = ", ".join(f"{p.designator}.{p.pin_number}" for p in power_outs)
            findings.append(
                CheckFinding(
                    rule_id="ERC-003",
                    severity="ERROR",
                    category="ERC",
                    net=net,
                    message=f"Multiple POWER_OUT pins driving the same net '{net}': {drivers}.",
                    suggestion="Avoid paralleling uncoordinated regulator outputs on the same power rail.",
                )
            )

    # ERC-004: Missing decoupling capacitor on IC positive power rails
    caps_by_net: dict[str, list[str]] = defaultdict(list)
    for page in project.schematics:
        for comp in page.components:
            _, _, dnp = _effective_component_state(comp, variant)
            if dnp:
                continue
            if comp.designator.upper().startswith("C"):
                pin_nets = {p.net for p in comp.pins if p.net}
                if any(_is_gnd_net(n) for n in pin_nets):
                    for n in pin_nets:
                        if _is_positive_rail(n):
                            caps_by_net[n].append(comp.designator)

    for page in project.schematics:
        for comp in page.components:
            _, _, dnp = _effective_component_state(comp, variant)
            if dnp or not comp.is_ic:
                continue
            for pin in comp.pins:
                if pin.pin_type == "POWER_IN" and _is_positive_rail(pin.net):
                    if not caps_by_net.get(pin.net):
                        findings.append(
                            CheckFinding(
                                rule_id="ERC-004",
                                severity="WARNING",
                                category="ERC",
                                file=comp.source_file,
                                record_id=comp.record_id,
                                designator=comp.designator,
                                net=pin.net,
                                message=f"IC {comp.designator} power pin {pin.pin_name} on rail '{pin.net}' has no decoupling capacitor to GND.",
                                suggestion=f"Place a 100nF (0402/0603) bypass capacitor between {pin.net} and GND close to {comp.designator}.",
                            )
                        )

    return findings


# ---------------------------------------------------------------------------
# SYNC: Schematic <-> PCB Netlist & Footprint Consistency
# ---------------------------------------------------------------------------


def _run_sync(project: Eprj3Project, variant: AssemblyVariant | None) -> list[CheckFinding]:
    findings: list[CheckFinding] = []
    if not project.schematics or not project.pcbs:
        return findings

    sch_comps: dict[str, SchematicComponent] = {}
    for page in project.schematics:
        for comp in page.components:
            if comp.designator:
                sch_comps[comp.designator] = comp

    pcb_fps: dict[str, PcbFootprint] = {}
    for pcb in project.pcbs:
        for fp in pcb.footprints:
            if fp.designator:
                pcb_fps[fp.designator] = fp

    # SYNC-001: Missing on PCB
    for des, comp in sorted(sch_comps.items()):
        _, _, dnp = _effective_component_state(comp, variant)
        if dnp:
            continue
        if des not in pcb_fps:
            findings.append(
                CheckFinding(
                    rule_id="SYNC-001",
                    severity="ERROR",
                    category="SYNC",
                    file=comp.source_file,
                    record_id=comp.record_id,
                    designator=des,
                    message=f"Schematic component '{des}' ({comp.value}, {comp.footprint}) is missing on PCB.",
                    suggestion="Run 'Update PCB from Schematic' in EasyEDA Pro before manufacturing.",
                )
            )

    # SYNC-002: Orphan on PCB
    for des, fp in sorted(pcb_fps.items()):
        if des not in sch_comps:
            findings.append(
                CheckFinding(
                    rule_id="SYNC-002",
                    severity="ERROR",
                    category="SYNC",
                    file=fp.source_file,
                    record_id=fp.record_id,
                    designator=des,
                    message=f"Orphan PCB footprint '{des}' ({fp.footprint}) has no matching schematic component.",
                    suggestion="Remove orphan footprint from PCB or add corresponding symbol to schematic.",
                )
            )

    # SYNC-003 & SYNC-004: Footprint & pin-to-pad netlist match
    for des in sorted(set(sch_comps) & set(pcb_fps)):
        comp = sch_comps[des]
        fp = pcb_fps[des]
        if comp.footprint and fp.footprint and comp.footprint != fp.footprint:
            findings.append(
                CheckFinding(
                    rule_id="SYNC-003",
                    severity="ERROR",
                    category="SYNC",
                    file=fp.source_file,
                    record_id=fp.record_id,
                    designator=des,
                    measured=fp.footprint,
                    limit=comp.footprint,
                    message=f"Footprint mismatch for '{des}': schematic='{comp.footprint}' vs PCB='{fp.footprint}'.",
                    suggestion="Synchronize PCB footprint package with schematic property.",
                )
            )

        pad_by_num = {pad.pad_number: pad for pad in fp.pads}
        for pin in comp.pins:
            if pin.pin_type == "NC" or not pin.net:
                continue
            pad = pad_by_num.get(pin.pin_number)
            if pad is None:
                continue
            if pad.net != pin.net:
                findings.append(
                    CheckFinding(
                        rule_id="SYNC-004",
                        severity="ERROR",
                        category="SYNC",
                        file=fp.source_file,
                        record_id=pad.pad_id,
                        designator=des,
                        net=pin.net,
                        measured=pad.net or "<unconnected>",
                        limit=pin.net,
                        message=f"Netlist mismatch on {des}.{pin.pin_number}: schematic net='{pin.net}' vs PCB pad net='{pad.net or '<unconnected>'}'.",
                        suggestion="Re-import netlist into PCB and re-route affected pad.",
                    )
                )

    return findings


# ---------------------------------------------------------------------------
# DFM: JLCPCB Process & 2D PCB Geometry Verification
# ---------------------------------------------------------------------------


def _track_segments(track: PcbTrack) -> list[tuple[float, float, float, float]]:
    segs: list[tuple[float, float, float, float]] = []
    for i in range(len(track.points) - 1):
        x1, y1 = track.points[i]
        x2, y2 = track.points[i + 1]
        segs.append((x1, y1, x2, y2))
    return segs


def _run_dfm_for_pcb(pcb: PcbDocument, rules: DesignRules) -> list[CheckFinding]:
    findings: list[CheckFinding] = []

    # DFM-001 (Trace width) & DFM-006 (Power trace width) & DFM-005 (Acute angle acid trap)
    for track in pcb.tracks:
        if track.width_mm < rules.min_trace_width_mm - 1e-6:
            findings.append(
                CheckFinding(
                    rule_id="DFM-001",
                    severity="ERROR",
                    category="DFM",
                    file=pcb.rel_path,
                    record_id=track.record_id,
                    net=track.net,
                    measured=f"{track.width_mm:.3f}mm",
                    limit=f">={rules.min_trace_width_mm:.3f}mm ({rules.profile_name})",
                    message=f"Track {track.record_id} on {track.layer} (net '{track.net}') width {track.width_mm:.3f}mm is below {rules.profile_name} minimum {rules.min_trace_width_mm:.3f}mm.",
                    suggestion=f"Widen track to at least {rules.min_trace_width_mm:.3f}mm.",
                )
            )
        if _is_power_net(track.net) and track.width_mm < rules.min_power_trace_width_mm - 1e-6:
            findings.append(
                CheckFinding(
                    rule_id="DFM-006",
                    severity="WARNING",
                    category="DFM",
                    file=pcb.rel_path,
                    record_id=track.record_id,
                    net=track.net,
                    measured=f"{track.width_mm:.3f}mm",
                    limit=f">={rules.min_power_trace_width_mm:.3f}mm",
                    message=f"Power rail track {track.record_id} (net '{track.net}') is narrow ({track.width_mm:.3f}mm < {rules.min_power_trace_width_mm:.3f}mm).",
                    suggestion="Increase power trace width or use copper pour to reduce IR drop and heating.",
                )
            )

        # DFM-005: Internal polyline acute angles (< 45 deg acid trap)
        for i in range(1, len(track.points) - 1):
            px, py = track.points[i]
            ax, ay = track.points[i - 1]
            bx, by = track.points[i + 1]
            ang = angle_between_segments_deg(ax - px, ay - py, bx - px, by - py)
            if ang is not None and ang < rules.min_track_angle_deg - 1e-3:
                findings.append(
                    CheckFinding(
                        rule_id="DFM-005",
                        severity="WARNING",
                        category="DFM",
                        file=pcb.rel_path,
                        record_id=track.record_id,
                        net=track.net,
                        measured=f"{ang:.1f}deg",
                        limit=f">={rules.min_track_angle_deg:.1f}deg",
                        message=f"Acute acid-trap bend ({ang:.1f}°) on track {track.record_id} (net '{track.net}') at ({px:.2f}, {py:.2f}).",
                        suggestion="Replace acute bend with 45° or 135° chamfered corners.",
                    )
                )

    # DFM-002: Via drill, diameter, and annular ring
    for via in pcb.vias:
        if via.drill_mm < rules.min_via_drill_mm - 1e-6:
            findings.append(
                CheckFinding(
                    rule_id="DFM-002",
                    severity="ERROR",
                    category="DFM",
                    file=pcb.rel_path,
                    record_id=via.record_id,
                    net=via.net,
                    measured=f"{via.drill_mm:.3f}mm",
                    limit=f">={rules.min_via_drill_mm:.3f}mm ({rules.profile_name})",
                    message=f"Via {via.record_id} drill {via.drill_mm:.3f}mm is below {rules.profile_name} limit {rules.min_via_drill_mm:.3f}mm.",
                    suggestion=f"Increase via drill to >= {rules.min_via_drill_mm:.3f}mm and outer diameter to >= {rules.min_via_diameter_mm:.3f}mm.",
                )
            )
        if via.diameter_mm < rules.min_via_diameter_mm - 1e-6:
            findings.append(
                CheckFinding(
                    rule_id="DFM-002",
                    severity="ERROR",
                    category="DFM",
                    file=pcb.rel_path,
                    record_id=via.record_id,
                    net=via.net,
                    measured=f"{via.diameter_mm:.3f}mm",
                    limit=f">={rules.min_via_diameter_mm:.3f}mm ({rules.profile_name})",
                    message=f"Via {via.record_id} outer diameter {via.diameter_mm:.3f}mm is below limit {rules.min_via_diameter_mm:.3f}mm.",
                    suggestion=f"Increase via outer diameter to >= {rules.min_via_diameter_mm:.3f}mm.",
                )
            )
        annular = (via.diameter_mm - via.drill_mm) / 2.0
        if annular < rules.min_annular_ring_mm - 1e-6:
            findings.append(
                CheckFinding(
                    rule_id="DFM-002",
                    severity="ERROR",
                    category="DFM",
                    file=pcb.rel_path,
                    record_id=via.record_id,
                    net=via.net,
                    measured=f"{annular:.3f}mm",
                    limit=f">={rules.min_annular_ring_mm:.3f}mm",
                    message=f"Via {via.record_id} annular ring {annular:.3f}mm is below minimum {rules.min_annular_ring_mm:.3f}mm.",
                    suggestion="Increase via outer diameter so (diameter - drill)/2 >= annular ring limit.",
                )
            )

    # DFM-003: Exact 2D Track-to-Track and Track-to-Pad copper clearance on same layer, different nets
    tracks_by_layer: dict[str, list[PcbTrack]] = defaultdict(list)
    for t in pcb.tracks:
        tracks_by_layer[t.layer].append(t)

    for layer, layer_tracks in sorted(tracks_by_layer.items()):
        n = len(layer_tracks)
        for i in range(n):
            t1 = layer_tracks[i]
            segs1 = _track_segments(t1)
            for j in range(i + 1, n):
                t2 = layer_tracks[j]
                if t1.net and t2.net and t1.net == t2.net:
                    continue
                segs2 = _track_segments(t2)
                min_edge_gap = float("inf")
                for s1 in segs1:
                    for s2 in segs2:
                        center_dist = segment_to_segment_distance(*s1, *s2)
                        edge_gap = center_dist - (t1.width_mm + t2.width_mm) / 2.0
                        if edge_gap < min_edge_gap:
                            min_edge_gap = edge_gap
                if min_edge_gap < rules.min_clearance_mm - 1e-6:
                    findings.append(
                        CheckFinding(
                            rule_id="DFM-003",
                            severity="ERROR",
                            category="DFM",
                            file=pcb.rel_path,
                            record_id=f"{t1.record_id}<->{t2.record_id}",
                            net=f"{t1.net}/{t2.net}",
                            measured=f"{min_edge_gap:.3f}mm",
                            limit=f">={rules.min_clearance_mm:.3f}mm ({rules.profile_name})",
                            message=(
                                f"Copper clearance violation on {layer} between track {t1.record_id} (net '{t1.net}') "
                                f"and track {t2.record_id} (net '{t2.net}'): {min_edge_gap:.3f}mm < {rules.min_clearance_mm:.3f}mm."
                            ),
                            suggestion=f"Increase spacing between '{t1.net}' and '{t2.net}' to >= {rules.min_clearance_mm:.3f}mm.",
                        )
                    )

    # Track-to-Pad clearance
    all_pads: list[PcbPad] = [pad for fp in pcb.footprints for pad in fp.pads]
    for pad in all_pads:
        pad_radius = max(pad.width_mm, pad.height_mm) / 2.0
        for track in tracks_by_layer.get(pad.layer, []):
            if pad.net and track.net and pad.net == track.net:
                continue
            for seg in _track_segments(track):
                dist = point_to_segment_distance(pad.x, pad.y, *seg)
                edge_gap = dist - pad_radius - track.width_mm / 2.0
                if edge_gap < rules.min_clearance_mm - 1e-6:
                    findings.append(
                        CheckFinding(
                            rule_id="DFM-003",
                            severity="ERROR",
                            category="DFM",
                            file=pcb.rel_path,
                            record_id=f"{track.record_id}<->{pad.pad_id}",
                            designator=pad.component_designator,
                            net=f"{track.net}/{pad.net}",
                            measured=f"{edge_gap:.3f}mm",
                            limit=f">={rules.min_clearance_mm:.3f}mm",
                            message=(
                                f"Track {track.record_id} (net '{track.net}') violates clearance to pad "
                                f"{pad.component_designator}.{pad.pad_number} (net '{pad.net}'): {edge_gap:.3f}mm < {rules.min_clearance_mm:.3f}mm."
                            ),
                            suggestion="Re-route track away from foreign-net pad.",
                        )
                    )
                    break

    # DFM-004: Copper-to-Board-Edge clearance
    if pcb.outline is not None:
        o = pcb.outline
        for track in pcb.tracks:
            half_w = track.width_mm / 2.0
            for px, py in track.points:
                edge_dist = min(
                    px - o.min_x - half_w,
                    o.max_x - px - half_w,
                    py - o.min_y - half_w,
                    o.max_y - py - half_w,
                )
                if edge_dist < rules.min_edge_clearance_mm - 1e-6:
                    findings.append(
                        CheckFinding(
                            rule_id="DFM-004",
                            severity="ERROR",
                            category="DFM",
                            file=pcb.rel_path,
                            record_id=track.record_id,
                            net=track.net,
                            measured=f"{edge_dist:.3f}mm",
                            limit=f">={rules.min_edge_clearance_mm:.3f}mm",
                            message=(
                                f"Track {track.record_id} (net '{track.net}') copper is {edge_dist:.3f}mm from board edge "
                                f"(< {rules.min_edge_clearance_mm:.3f}mm JLCPCB V-cut/routing safety margin)."
                            ),
                            suggestion=f"Pull track back at least {rules.min_edge_clearance_mm:.3f}mm from PCB outline.",
                        )
                    )
                    break
        for via in pcb.vias:
            r = via.diameter_mm / 2.0
            edge_dist = min(
                via.x - o.min_x - r,
                o.max_x - via.x - r,
                via.y - o.min_y - r,
                o.max_y - via.y - r,
            )
            if edge_dist < rules.min_edge_clearance_mm - 1e-6:
                findings.append(
                    CheckFinding(
                        rule_id="DFM-004",
                        severity="ERROR",
                        category="DFM",
                        file=pcb.rel_path,
                        record_id=via.record_id,
                        net=via.net,
                        measured=f"{edge_dist:.3f}mm",
                        limit=f">={rules.min_edge_clearance_mm:.3f}mm",
                        message=f"Via {via.record_id} copper is {edge_dist:.3f}mm from board edge (< {rules.min_edge_clearance_mm:.3f}mm).",
                        suggestion="Move via inward away from board outline.",
                    )
                )

    return findings


def verify_project(
    project: Eprj3Project,
    variant_name: str | None = None,
) -> VerificationReport:
    """Run full SCHEMA + ERC + SYNC + DFM + BOM deterministic verification."""
    findings: list[CheckFinding] = list(project.parse_findings)
    variant = project.variants.get(variant_name) if variant_name else None

    bom_lines, bom_findings = build_bom(project, variant_name=variant_name)
    findings.extend(bom_findings)
    findings.extend(_run_erc(project, variant=variant))
    findings.extend(_run_sync(project, variant=variant))
    for pcb in project.pcbs:
        findings.extend(_run_dfm_for_pcb(pcb, project.rules))

    summary: dict[str, dict[str, int]] = {}
    for cat in ("SCHEMA", "ERC", "SYNC", "DFM", "BOM"):
        summary[cat] = {"ERROR": 0, "WARNING": 0, "INFO": 0}
    for f in findings:
        if f.category not in summary:
            summary[f.category] = {"ERROR": 0, "WARNING": 0, "INFO": 0}
        summary[f.category][f.severity] = summary[f.category].get(f.severity, 0) + 1

    error_count = sum(1 for f in findings if f.severity == "ERROR")
    warning_count = sum(1 for f in findings if f.severity == "WARNING")
    info_count = sum(1 for f in findings if f.severity == "INFO")

    return VerificationReport(
        project_name=project.project_name,
        root_dir=project.root_dir,
        profile=project.rules.profile_name,
        variant=variant_name,
        passed=(error_count == 0),
        error_count=error_count,
        warning_count=warning_count,
        info_count=info_count,
        summary_by_category=summary,
        findings=findings,
        bom=bom_lines,
        rules=project.rules,
    )
