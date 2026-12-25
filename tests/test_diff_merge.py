"""Unit tests for semantic .eprj3 diff and 3-way Git merge engine."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eprj3_guard.diff_merge import diff_projects, merge_projects, write_merged_project
from eprj3_guard.parser import parse_eprj3_project

FIXTURES = ROOT / "fixtures" / "case3_stm32_git_merge"


class TestSemanticDiffAndMerge(unittest.TestCase):
    def test_semantic_diff_base_to_ours(self) -> None:
        base = parse_eprj3_project(FIXTURES / "base")
        ours = parse_eprj3_project(FIXTURES / "ours")
        changes = diff_projects(base, ours)
        by_id = {c.record_id: c for c in changes}
        self.assertIn("stm-u3", by_id)
        self.assertEqual(by_id["stm-u3"].change_type, "ADDED")
        self.assertIn("stm-r1", by_id)
        self.assertEqual(by_id["stm-r1"].change_type, "MODIFIED")
        self.assertEqual(by_id["stm-r1"].field_changes["value"]["before"], "10k")
        self.assertEqual(by_id["stm-r1"].field_changes["value"]["after"], "4.7k")

    def test_3way_merge_detects_conflict_and_merges_disjoint_fields(self) -> None:
        base = parse_eprj3_project(FIXTURES / "base")
        ours = parse_eprj3_project(FIXTURES / "ours")
        theirs = parse_eprj3_project(FIXTURES / "theirs")

        res = merge_projects(base, ours, theirs)
        self.assertFalse(res.clean)
        self.assertEqual(len(res.conflicts), 1)
        conflict = res.conflicts[0]
        self.assertEqual(conflict.record_id, "stm-r1")
        self.assertEqual(conflict.field, "value")
        self.assertEqual(conflict.base_value, "10k")
        self.assertEqual(conflict.ours_value, "4.7k")
        self.assertEqual(conflict.theirs_value, "2.2k")

        # Verify disjoint edits on stm-c1 (value from ours + footprint from theirs) and both new parts (U3 & J2) are merged!
        sch_recs = res.merged_files["sch/MainSheet/Page1.esch2"]
        rec_map = {r.record_id: r for r in sch_recs}
        self.assertIn("stm-u3", rec_map)
        self.assertIn("stm-j2", rec_map)
        self.assertEqual(rec_map["stm-c1"].inner["value"], "1uF")
        self.assertEqual(rec_map["stm-c1"].inner["footprint"], "C0805")
        self.assertEqual(rec_map["stm-c1"].ticket, 4)  # max(1, 2, 3) + 1

    def test_3way_merge_clean_and_write_roundtrip(self) -> None:
        base = parse_eprj3_project(FIXTURES / "base")
        ours = parse_eprj3_project(FIXTURES / "ours")
        theirs_clean = parse_eprj3_project(FIXTURES / "theirs_clean")

        res = merge_projects(base, ours, theirs_clean)
        self.assertTrue(res.clean, msg=f"Unexpected conflicts: {res.conflicts}")
        self.assertGreaterEqual(res.auto_merged_count, 4)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "merged_stm32"
            write_merged_project(FIXTURES / "base", res, out_dir)
            reloaded = parse_eprj3_project(out_dir)
            designators = {c.designator for c in reloaded.schematics[0].components}
            self.assertEqual(designators, {"U1", "R1", "C1", "U3", "J2"})
            c1 = next(c for c in reloaded.schematics[0].components if c.designator == "C1")
            self.assertEqual(c1.value, "1uF")
            self.assertEqual(c1.footprint, "C0805")


if __name__ == "__main__":
    unittest.main()
