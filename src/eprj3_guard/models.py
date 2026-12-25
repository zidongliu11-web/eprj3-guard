"""Typed data models for EasyEDA Pro (.eprj3) projects, findings, diffs, and merges."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class LogRecord:
    """One record in an EasyEDA Pro .esch2 / .epcb2 / .ecfg / .epan2 log-document file."""

    line_no: int
    record_type: str
    record_id: str
    ticket: int
    outer: dict[str, Any]
    inner: dict[str, Any]
    source_file: str = ""
    section_uuid: str = ""
    is_tombstone: bool = False
    has_trailing_pipe: bool = False

    def composite_key(self) -> tuple[str, str, str]:
        return (self.section_uuid, self.record_type, self.record_id)

    def to_log_line(self) -> str:
        import json

        outer_obj = dict(self.outer)
        outer_obj["type"] = self.record_type
        if not (self.record_type == "DOCHEAD" and "id" not in self.outer):
            outer_obj["id"] = self.record_id
        outer_obj["ticket"] = self.ticket
        outer_str = json.dumps(outer_obj, ensure_ascii=False, separators=(",", ":"))
        if self.is_tombstone:
            return outer_str + "|||"
        inner_str = json.dumps(self.inner, ensure_ascii=False, separators=(",", ":"))
        if self.has_trailing_pipe:
            return outer_str + "||" + inner_str + "|"
        return outer_str + " || " + inner_str


@dataclass
class SchematicPin:
    pin_id: str
    component_id: str
    designator: str
    pin_number: str
    pin_name: str
    pin_type: str  # PASSIVE, INPUT, OUTPUT, BIDIR, POWER_IN, POWER_OUT, NC
    x: float
    y: float
    net: str = ""


@dataclass
class SchematicComponent:
    record_id: str
    designator: str
    value: str
    footprint: str
    lcsc_part: str = ""
    manufacturer: str = ""
    mpn: str = ""
    dnp: bool = False
    is_ic: bool = False
    x: float = 0.0
    y: float = 0.0
    source_file: str = ""
    pins: list[SchematicPin] = field(default_factory=list)
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class SchematicWire:
    record_id: str
    net: str
    points: list[tuple[float, float]]
    source_file: str = ""


@dataclass
class NetLabel:
    record_id: str
    net: str
    x: float
    y: float
    is_power: bool = False
    is_port: bool = False
    source_file: str = ""


@dataclass
class SchematicPage:
    name: str
    group: str
    rel_path: str
    records: list[LogRecord] = field(default_factory=list)
    components: list[SchematicComponent] = field(default_factory=list)
    wires: list[SchematicWire] = field(default_factory=list)
    net_labels: list[NetLabel] = field(default_factory=list)


@dataclass
class PcbPad:
    pad_id: str
    component_designator: str
    pad_number: str
    net: str
    layer: str
    x: float
    y: float
    width_mm: float
    height_mm: float
    drill_mm: float = 0.0


@dataclass
class PcbFootprint:
    record_id: str
    designator: str
    footprint: str
    layer: str
    x: float
    y: float
    rotation: float = 0.0
    source_file: str = ""
    pads: list[PcbPad] = field(default_factory=list)


@dataclass
class PcbTrack:
    record_id: str
    net: str
    layer: str
    width_mm: float
    points: list[tuple[float, float]]
    source_file: str = ""


@dataclass
class PcbVia:
    record_id: str
    net: str
    x: float
    y: float
    drill_mm: float
    diameter_mm: float
    source_file: str = ""


@dataclass
class PcbBoardOutline:
    min_x: float
    min_y: float
    max_x: float
    max_y: float


@dataclass
class PcbDocument:
    name: str
    rel_path: str
    layers: int = 2
    records: list[LogRecord] = field(default_factory=list)
    footprints: list[PcbFootprint] = field(default_factory=list)
    tracks: list[PcbTrack] = field(default_factory=list)
    vias: list[PcbVia] = field(default_factory=list)
    outline: PcbBoardOutline | None = None


@dataclass
class DesignRules:
    profile_name: str = "jlc-2layer-standard"
    layers: int = 2
    min_trace_width_mm: float = 0.127  # 5 mil (JLCPCB 2-layer standard)
    min_clearance_mm: float = 0.127  # 5 mil
    min_via_drill_mm: float = 0.30
    min_via_diameter_mm: float = 0.45
    min_annular_ring_mm: float = 0.075
    min_edge_clearance_mm: float = 0.30
    min_power_trace_width_mm: float = 0.30
    min_track_angle_deg: float = 45.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AssemblyVariant:
    name: str
    rel_path: str
    dnp_designators: set[str] = field(default_factory=set)
    value_overrides: dict[str, str] = field(default_factory=dict)
    lcsc_overrides: dict[str, str] = field(default_factory=dict)


@dataclass
class CheckFinding:
    rule_id: str
    severity: str  # ERROR, WARNING, INFO
    category: str  # SCHEMA, ERC, SYNC, DFM, BOM
    message: str
    file: str = ""
    record_id: str = ""
    designator: str = ""
    net: str = ""
    measured: str = ""
    limit: str = ""
    suggestion: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Eprj3Project:
    root_dir: str
    project_name: str
    index_file: str
    metadata: dict[str, Any] = field(default_factory=dict)
    schematics: list[SchematicPage] = field(default_factory=list)
    pcbs: list[PcbDocument] = field(default_factory=list)
    rules: DesignRules = field(default_factory=DesignRules)
    variants: dict[str, AssemblyVariant] = field(default_factory=dict)
    panels: list[str] = field(default_factory=list)
    parse_findings: list[CheckFinding] = field(default_factory=list)

    def all_records_by_file(self) -> dict[str, list[LogRecord]]:
        mapping: dict[str, list[LogRecord]] = {}
        for sch in self.schematics:
            mapping[sch.rel_path] = list(sch.records)
        for pcb in self.pcbs:
            mapping[pcb.rel_path] = list(pcb.records)
        return mapping


@dataclass
class DiffEntry:
    file: str
    record_id: str
    record_type: str
    change_type: str  # ADDED, REMOVED, MODIFIED, TICKET_ONLY
    label: str = ""
    field_changes: dict[str, dict[str, Any]] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MergeConflict:
    file: str
    record_id: str
    record_type: str
    field: str
    base_value: Any
    ours_value: Any
    theirs_value: Any
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class MergeResult:
    clean: bool
    merged_files: dict[str, list[LogRecord]] = field(default_factory=dict)
    auto_merged_count: int = 0
    conflicts: list[MergeConflict] = field(default_factory=list)
    summary: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clean": self.clean,
            "auto_merged_count": self.auto_merged_count,
            "conflict_count": len(self.conflicts),
            "conflicts": [c.to_dict() for c in self.conflicts],
            "merged_files": sorted(self.merged_files.keys()),
            "summary": self.summary,
        }
