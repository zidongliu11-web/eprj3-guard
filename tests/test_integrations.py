"""Integration tests for MCP JSON-RPC 2.0 server, lceda-pro bridge, Gemini dry-run, and CLI."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from eprj3_guard.cli import main as cli_main
from eprj3_guard.easyeda_bridge import execute_bridge_plan
from eprj3_guard.gemini_advisor import generate_gemini_advice
from eprj3_guard.mcp_server import handle_jsonrpc_request, serve_stdio
from eprj3_guard.parser import parse_eprj3_project
from eprj3_guard.verifier import verify_project

FIXTURES = ROOT / "fixtures"


class TestIntegrationsAndCLI(unittest.TestCase):
    def test_mcp_initialize_list_and_verify_call(self) -> None:
        init_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(init_resp["result"]["serverInfo"]["name"], "eprj3-guard")

        list_resp = handle_jsonrpc_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tool_names = {t["name"] for t in list_resp["result"]["tools"]}
        self.assertTrue(
            {"eprj3_inspect", "eprj3_verify", "eprj3_diff", "eprj3_merge", "eprj3_bom_export", "easyeda_cli_plan"}.issubset(
                tool_names
            )
        )

        # Test stdio transport loop
        req_lines = "\n".join(
            [
                json.dumps({"jsonrpc": "2.0", "id": 10, "method": "ping"}),
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 11,
                        "method": "tools/call",
                        "params": {
                            "name": "eprj3_verify",
                            "arguments": {"project_path": str(FIXTURES / "case1_usb_c_buck_clean")},
                        },
                    }
                ),
            ]
        ) + "\n"
        out_buf = io.StringIO()
        serve_stdio(io.StringIO(req_lines), out_buf)
        responses = [json.loads(line) for line in out_buf.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(responses), 2)
        verify_payload = json.loads(responses[1]["result"]["content"][0]["text"])
        self.assertTrue(verify_payload["passed"])
        self.assertEqual(verify_payload["error_count"], 0)

    def test_easyeda_bridge_mock_transport(self) -> None:
        plan_ok = execute_bridge_plan(FIXTURES / "case1_usb_c_buck_clean", action="drc", mode="mock")
        self.assertEqual(plan_ok.mode, "mock")
        self.assertTrue(plan_ok.ok)
        self.assertTrue(plan_ok.executed)
        self.assertEqual(plan_ok.output["transport"], "mock")

        plan_fail = execute_bridge_plan(FIXTURES / "case2_esp32_dfm_erc_faults", action="drc", mode="mock")
        self.assertFalse(plan_fail.ok)
        self.assertGreater(plan_fail.output["error_count"], 0)

    def test_gemini_advisor_dry_run(self) -> None:
        proj = parse_eprj3_project(FIXTURES / "case2_esp32_dfm_erc_faults")
        report = verify_project(proj)
        adv = generate_gemini_advice(report, dry_run=True)
        self.assertEqual(adv["provider"], "google-gemini")
        self.assertEqual(adv["mode"], "dry-run")
        self.assertGreater(len(adv["remediation_steps"]), 5)

    def test_cli_exit_codes_and_trace_log(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            trace_file = Path(tmp) / "audit.jsonl"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                # Clean project -> exit 0
                rc_clean = cli_main(
                    [
                        "verify",
                        str(FIXTURES / "case1_usb_c_buck_clean"),
                        "--format",
                        "json",
                        "--trace-log",
                        str(trace_file),
                    ]
                )
            self.assertEqual(rc_clean, 0)
            self.assertTrue(json.loads(buf.getvalue())["passed"])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                # Faulty project -> exit 2 (CI gate failure)
                rc_fault = cli_main(
                    [
                        "verify",
                        str(FIXTURES / "case2_esp32_dfm_erc_faults"),
                        "--format",
                        "json",
                        "--gemini-dry-run",
                        "--trace-log",
                        str(trace_file),
                    ]
                )
            self.assertEqual(rc_fault, 2)
            fault_json = json.loads(buf.getvalue())
            self.assertFalse(fault_json["passed"])
            self.assertEqual(fault_json["gemini_advisor"]["mode"], "dry-run")

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                # Conflicting merge -> exit 2
                rc_merge_conflict = cli_main(
                    [
                        "merge",
                        str(FIXTURES / "case3_stm32_git_merge" / "base"),
                        str(FIXTURES / "case3_stm32_git_merge" / "ours"),
                        str(FIXTURES / "case3_stm32_git_merge" / "theirs"),
                        "--format",
                        "json",
                    ]
                )
            self.assertEqual(rc_merge_conflict, 2)
            self.assertEqual(json.loads(buf.getvalue())["conflict_count"], 1)

            # Clean merge -> exit 0
            out_dir = Path(tmp) / "merged"
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_merge_ok = cli_main(
                    [
                        "merge",
                        str(FIXTURES / "case3_stm32_git_merge" / "base"),
                        str(FIXTURES / "case3_stm32_git_merge" / "ours"),
                        str(FIXTURES / "case3_stm32_git_merge" / "theirs_clean"),
                        "--output",
                        str(out_dir),
                        "--format",
                        "json",
                    ]
                )
            self.assertEqual(rc_merge_ok, 0)
            self.assertTrue(json.loads(buf.getvalue())["clean"])
            self.assertTrue((out_dir / "STM32_Motor_Ctrl.eprj3").exists())

            # Trace log written with 2 entries
            trace_lines = trace_file.read_text(encoding="utf-8").strip().splitlines()
            self.assertEqual(len(trace_lines), 2)


if __name__ == "__main__":
    unittest.main()
