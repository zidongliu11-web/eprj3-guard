"""Tests for native EasyEDA Pro V4.1.128 format (B1, B2), multi-DOCHEAD merge (B3), and B4 agent demo."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from eprj3_guard.diff_merge import diff_projects, merge_projects, write_merged_project
from eprj3_guard.easyeda_bridge import STANDARD_CLI_CANDIDATE_PATHS, detect_easyeda_cli
from eprj3_guard.parser import parse_eprj3_project, parse_log_file, serialize_log_records
from eprj3_guard.verifier import verify_project
import run_agent_workflow_demo

CASE6 = ROOT / "fixtures" / "case6_native_easyeda_v3"


class TestNativeEasyEdaV3(unittest.TestCase):
    def test_b1_trailing_pipe_tombstones_dochead_and_ecfg_logdoc(self) -> None:
        proj = parse_eprj3_project(CASE6 / "clean")
        # Zero SCHEMA errors/warnings on real trailing-|, ||| tombstone, DOCHEAD, and || .ecfg!
        self.assertEqual(proj.parse_findings, [], msg=f"Unexpected parse findings: {proj.parse_findings}")
        recs = proj.schematics[0].records
        self.assertTrue(any(r.record_type == "DOCHEAD" for r in recs))
        self.assertTrue(any(r.is_tombstone for r in recs))
        self.assertTrue(all(r.has_trailing_pipe for r in recs))

        # Round-trip serialization preserves trailing | and ||| tombstones and omits bogus DOCHEAD id
        serialized = serialize_log_records(recs)
        self.assertIn("|||", serialized)
        self.assertIn('{"type":"DOCHEAD","ticket":1}||{', serialized)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "rt.esch2"
            p.write_text(serialized, encoding="utf-8")
            reloaded, findings = parse_log_file(p, "rt.esch2")
            self.assertEqual(findings, [])
            self.assertEqual(len(reloaded), len(recs))
            self.assertEqual(sum(1 for r in reloaded if r.is_tombstone), sum(1 for r in recs if r.is_tombstone))

    def test_b2_native_v3_entities_and_mil_unit_dfm(self) -> None:
        # Clean native V4.1.128 project passes 100% (10mil=0.254mm trace, 12/24mil via, 48-layer outline)
        proj_clean = parse_eprj3_project(CASE6 / "clean")
        self.assertEqual(len(proj_clean.schematics[0].components), 2)
        self.assertEqual({c.designator for c in proj_clean.schematics[0].components}, {"R1", "C1"})
        self.assertEqual(len(proj_clean.pcbs[0].footprints), 2)
        self.assertIsNotNone(proj_clean.pcbs[0].outline)
        self.assertAlmostEqual(proj_clean.pcbs[0].outline.max_x, 25.4, places=2)  # 1000 mil = 25.4mm
        rep_clean = verify_project(proj_clean)
        self.assertTrue(rep_clean.passed, msg=f"Unexpected findings: {rep_clean.findings}")
        self.assertEqual(rep_clean.error_count, 0)

        # Faulty native V4.1.128 project detects 3.0mil trace (0.0762mm), 7/12mil via, and BAD-LCSC
        proj_faulty = parse_eprj3_project(CASE6 / "faulty")
        rep_faulty = verify_project(proj_faulty)
        self.assertFalse(rep_faulty.passed)
        rules = {f.rule_id for f in rep_faulty.findings}
        self.assertTrue({"DFM-001", "DFM-002", "BOM-002"}.issubset(rules))

    def test_b3_multi_dochead_repeated_ids_merge_without_collision(self) -> None:
        base = parse_eprj3_project(CASE6 / "clean")
        ours = parse_eprj3_project(CASE6 / "branch_ours")
        theirs = parse_eprj3_project(CASE6 / "branch_theirs")

        # Verify repeated IDs ("META", "e1") exist across multiple DOCHEAD sections in base
        base_recs = base.schematics[0].records
        e1_sections = {r.section_uuid for r in base_recs if r.record_id == "e1"}
        meta_sections = {r.section_uuid for r in base_recs if r.record_id == "META"}
        self.assertGreaterEqual(len(e1_sections), 2)
        self.assertGreaterEqual(len(meta_sections), 2)

        # Diff & 3-way merge preserve ALL sections without dropping repeated IDs
        diffs = diff_projects(base, ours)
        self.assertGreaterEqual(len(diffs), 1)
        res = merge_projects(base, ours, theirs)
        self.assertTrue(res.clean, msg=f"Unexpected merge conflicts: {res.conflicts}")

        merged_sch = res.merged_files["sch/Schematic1/Page1.esch2"]
        merged_e1_sections = {r.section_uuid for r in merged_sch if r.record_id == "e1"}
        merged_meta_sections = {r.section_uuid for r in merged_sch if r.record_id == "META"}
        self.assertEqual(merged_e1_sections, e1_sections)
        self.assertEqual(merged_meta_sections, meta_sections)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "merged_native"
            write_merged_project(CASE6 / "clean", res, out_dir)
            reloaded = parse_eprj3_project(out_dir)
            self.assertEqual(reloaded.parse_findings, [])
            r1 = next(c for c in reloaded.schematics[0].components if c.designator == "R1")
            c1 = next(c for c in reloaded.schematics[0].components if c.designator == "C1")
            self.assertEqual(r1.value, "4.7k")  # from ours
            self.assertEqual(c1.value, "1uF")   # from theirs

    def test_b4_macos_bundle_path_detection_and_agent_closed_loop_demo(self) -> None:
        self.assertTrue(
            any("JLCEDA Pro.app/Contents/MacOS/lceda-pro" in p for p in STANDARD_CLI_CANDIDATE_PATHS)
        )
        with tempfile.TemporaryDirectory() as tmp:
            fake_bin = Path(tmp) / "lceda-pro"
            fake_bin.write_text("#!/bin/sh\necho '4.1.128'\n", encoding="utf-8")
            detected = detect_easyeda_cli(extra_candidates=(str(fake_bin),))
            self.assertEqual(detected, str(fake_bin))

        summary = run_agent_workflow_demo.run_demo(dry_run=True, out_dir=None)
        self.assertTrue(summary["closed_loop_passed"])
        self.assertGreater(summary["before_errors"], 0)
        self.assertEqual(summary["after_errors"], 0)


if __name__ == "__main__":
    unittest.main()
