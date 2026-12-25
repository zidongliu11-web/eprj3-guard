"""Unit tests for .eprj3 folder and || log-document parser/serializer."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eprj3_guard.parser import (
    parse_eprj3_project,
    parse_log_file,
    serialize_log_records,
    write_log_records,
)

FIXTURES = ROOT / "fixtures"


class TestEprj3Parser(unittest.TestCase):
    def test_parse_case1_clean_project(self) -> None:
        proj = parse_eprj3_project(FIXTURES / "case1_usb_c_buck_clean")
        self.assertEqual(proj.project_name, "USB_C_Buck_Clean")
        self.assertEqual(proj.index_file, "USB_C_Buck_Clean.eprj3")
        self.assertEqual(len(proj.schematics), 1)
        self.assertEqual(len(proj.pcbs), 1)
        self.assertEqual(len(proj.schematics[0].components), 10)
        self.assertEqual(len(proj.pcbs[0].footprints), 10)
        self.assertEqual(len(proj.pcbs[0].tracks), 4)
        self.assertEqual(len(proj.pcbs[0].vias), 2)
        self.assertIn("Default", proj.variants)
        self.assertIn("LowCost_NoLED", proj.variants)
        self.assertIn("D1", proj.variants["LowCost_NoLED"].dnp_designators)
        self.assertEqual(len(proj.parse_findings), 0)

    def test_parse_via_index_file_path(self) -> None:
        proj = parse_eprj3_project(
            FIXTURES / "case1_usb_c_buck_clean" / "USB_C_Buck_Clean.eprj3"
        )
        self.assertEqual(proj.project_name, "USB_C_Buck_Clean")
        self.assertEqual(len(proj.schematics[0].components), 10)

    def test_log_record_round_trip(self) -> None:
        proj = parse_eprj3_project(FIXTURES / "case1_usb_c_buck_clean")
        original_recs = proj.schematics[0].records
        text = serialize_log_records(original_recs)
        self.assertIn(" || ", text)
        with tempfile.TemporaryDirectory() as tmp:
            out_file = Path(tmp) / "roundtrip.esch2"
            write_log_records(out_file, original_recs)
            reloaded, findings = parse_log_file(out_file, "roundtrip.esch2")
            self.assertEqual(findings, [])
            self.assertEqual(len(reloaded), len(original_recs))
            for a, b in zip(original_recs, reloaded):
                self.assertEqual(a.record_id, b.record_id)
                self.assertEqual(a.record_type, b.record_type)
                self.assertEqual(a.ticket, b.ticket)
                self.assertEqual(a.inner, b.inner)

    def test_malformed_boundary_graceful_handling(self) -> None:
        proj = parse_eprj3_project(FIXTURES / "case5_malformed_boundary")
        # Valid record should still be parsed alongside structured SCHEMA findings
        self.assertEqual(len(proj.schematics), 1)
        self.assertEqual(len(proj.schematics[0].components), 1)
        self.assertEqual(proj.schematics[0].components[0].designator, "R1")
        rule_ids = {f.rule_id for f in proj.parse_findings}
        self.assertIn("SCHEMA-001", rule_ids)  # Malformed || line & corrupt line
        self.assertIn("SCHEMA-005", rule_ids)  # Empty .evar file
        self.assertIn("SCHEMA-008", rule_ids)  # Missing .epcb2 PCB


if __name__ == "__main__":
    unittest.main()
