"""Unit tests for deterministic ERC, SYNC, JLCPCB DFM geometry, and BOM verifier."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eprj3_guard.parser import parse_eprj3_project
from eprj3_guard.verifier import (
    angle_between_segments_deg,
    build_bom,
    export_bom_csv,
    segment_to_segment_distance,
    verify_project,
)

FIXTURES = ROOT / "fixtures"


class TestGeometryAndVerifier(unittest.TestCase):
    def test_exact_2d_geometry_helpers(self) -> None:
        # Parallel segments 0.25mm apart
        self.assertAlmostEqual(
            segment_to_segment_distance(0.0, 0.0, 10.0, 0.0, 0.0, 0.25, 10.0, 0.25),
            0.25,
            places=6,
        )
        # Crossing segments -> 0 distance
        self.assertAlmostEqual(
            segment_to_segment_distance(0.0, 0.0, 10.0, 10.0, 0.0, 10.0, 10.0, 0.0),
            0.0,
            places=6,
        )
        # 90-degree angle vs acute angle
        self.assertAlmostEqual(angle_between_segments_deg(1.0, 0.0, 0.0, 1.0), 90.0, places=4)
        self.assertLess(angle_between_segments_deg(1.0, 0.0, 1.0, 0.5), 30.0)

    def test_case1_clean_buck_passes(self) -> None:
        proj = parse_eprj3_project(FIXTURES / "case1_usb_c_buck_clean")
        report = verify_project(proj)
        self.assertTrue(report.passed, msg=f"Unexpected errors: {report.findings}")
        self.assertEqual(report.error_count, 0)
        self.assertEqual(report.warning_count, 0)
        # Check variant-aware BOM
        bom_lowcost, bom_findings = build_bom(proj, variant_name="LowCost_NoLED")
        self.assertEqual(bom_findings, [])
        d1_lines = [b for b in bom_lowcost if "D1" in b.designators]
        self.assertEqual(len(d1_lines), 1)
        self.assertTrue(d1_lines[0].dnp)
        csv_out = export_bom_csv(bom_lowcost)
        self.assertIn("C2765186", csv_out)
        self.assertIn("YES", csv_out)

    def test_case2_injected_faults_all_detected(self) -> None:
        proj = parse_eprj3_project(FIXTURES / "case2_esp32_dfm_erc_faults")
        report = verify_project(proj)
        self.assertFalse(report.passed)
        rule_ids = {f.rule_id for f in report.findings}
        expected_rules = {
            "ERC-001",  # Duplicate R2
            "ERC-002",  # Floating EN pin
            "ERC-003",  # 3V3 <-> GND short
            "ERC-004",  # Missing decoupling cap on U2 VDD_SENSOR
            "SYNC-001",  # R9 missing on PCB
            "SYNC-002",  # Orphan TP99 on PCB
            "SYNC-003",  # C3 footprint mismatch C0603 vs C0402
            "SYNC-004",  # U1.4 net mismatch SPI_CLK vs WRONG_NET
            "DFM-001",  # 0.08mm thin trace
            "DFM-002",  # 0.18mm via drill & tiny annular ring
            "DFM-003",  # 0.06mm copper clearance collision
            "DFM-004",  # Track 0.10mm from board edge
            "DFM-005",  # Acute acid-trap bend
            "BOM-002",  # INVALID-PART LCSC code
        }
        missing = expected_rules - rule_ids
        self.assertEqual(missing, set(), msg=f"Missed injected rules: {missing}")

    def test_case4_process_profile_sensitivity(self) -> None:
        # Same board FAILS 2-layer standard (0.127mm/0.30mm)
        proj_2l = parse_eprj3_project(
            FIXTURES / "case4_4layer_highspeed_profile",
            profile="jlc-2layer-standard",
        )
        rep_2l = verify_project(proj_2l)
        self.assertFalse(rep_2l.passed)
        rules_2l = {f.rule_id for f in rep_2l.findings}
        self.assertIn("DFM-001", rules_2l)
        self.assertIn("DFM-002", rules_2l)

        # Same board PASSES 4-layer standard (0.09mm/0.20mm)
        proj_4l = parse_eprj3_project(
            FIXTURES / "case4_4layer_highspeed_profile",
            profile="jlc-4layer-standard",
        )
        rep_4l = verify_project(proj_4l)
        self.assertTrue(rep_4l.passed, msg=f"Unexpected 4L errors: {rep_4l.findings}")
        self.assertEqual(rep_4l.error_count, 0)

    def test_case5_malformed_reports_schema_errors(self) -> None:
        proj = parse_eprj3_project(FIXTURES / "case5_malformed_boundary")
        report = verify_project(proj)
        self.assertFalse(report.passed)
        self.assertGreaterEqual(report.summary_by_category["SCHEMA"]["ERROR"], 2)


if __name__ == "__main__":
    unittest.main()
