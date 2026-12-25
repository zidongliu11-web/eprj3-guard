"""EasyEDA Pro (lceda-pro / easyeda-pro) CLI bridge with explicit live and headless-mock modes."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .parser import parse_eprj3_project
from .verifier import verify_project

MIN_EASYEDA_CLI_VERSION = (4, 1, 70)

STANDARD_CLI_CANDIDATE_PATHS: tuple[str, ...] = (
    "/Applications/JLCEDA Pro.app/Contents/MacOS/lceda-pro",
    "/Applications/EasyEDA Pro.app/Contents/MacOS/easyeda-pro",
    "~/Applications/JLCEDA Pro.app/Contents/MacOS/lceda-pro",
    "~/Applications/EasyEDA Pro.app/Contents/MacOS/easyeda-pro",
    "/opt/lceda-pro/lceda-pro",
    "/usr/local/bin/lceda-pro",
    "C:/Program Files/JLCEDA Pro/lceda-pro.exe",
    "C:/Program Files/EasyEDA Pro/easyeda-pro.exe",
)


EDA_JS_SNIPPETS: dict[str, str] = {
    "erc": (
        "const res = await eda.sch_Drc.check(false, false); "
        "return JSON.stringify({action: 'erc', passed: Boolean(res), raw: res});"
    ),
    "drc": (
        "const res = await eda.pcb_Drc.check(false, false); "
        "return JSON.stringify({action: 'drc', passed: Boolean(res), raw: res});"
    ),
    "export-bom": (
        "const bom = await eda.pcb_ManufactureData.getBomFile('bom.csv'); "
        "return JSON.stringify({action: 'export-bom', ok: Boolean(bom)});"
    ),
    "export-all": (
        "const drc = await eda.pcb_Drc.check(false, false); "
        "const gerber = await eda.pcb_ManufactureData.getGerberFile('gerber.zip'); "
        "const bom = await eda.pcb_ManufactureData.getBomFile('bom.csv'); "
        "const cpl = await eda.pcb_ManufactureData.getPickAndPlaceFile('cpl.csv'); "
        "return JSON.stringify({action: 'export-all', drc: Boolean(drc), gerber: Boolean(gerber), bom: Boolean(bom), cpl: Boolean(cpl)});"
    ),
}


@dataclass
class BridgeCommandPlan:
    mode: str  # "live" or "mock"
    binary: str
    project_path: str
    action: str
    commands: list[list[str]] = field(default_factory=list)
    executed: bool = False
    ok: bool = True
    output: dict[str, Any] = field(default_factory=dict)
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_easyeda_cli(
    extra_candidates: tuple[str, ...] = (),
) -> str | None:
    """Locate lceda-pro / easyeda-pro CLI binary via env vars, PATH, or standard macOS/Linux/Win bundles."""
    for env_var in ("LCEDA_PRO_PATH", "EASYEDA_CLI_BIN"):
        env_bin = os.environ.get(env_var, "").strip()
        if env_bin and Path(env_bin).expanduser().exists():
            return str(Path(env_bin).expanduser())
    for name in ("lceda-pro", "easyeda-pro", "easyeda-cli"):
        found = shutil.which(name)
        if found:
            return found
    for raw_path in (*extra_candidates, *STANDARD_CLI_CANDIDATE_PATHS):
        p = Path(raw_path).expanduser()
        if p.exists():
            return str(p)
    return None


def probe_cli_version(binary_path: str, timeout_sec: int = 5) -> dict[str, Any]:
    """Probe lceda-pro --help / --version to check >= 4.1.70 CLI support."""
    try:
        proc = subprocess.run(
            [binary_path, "--help"],
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
        combined = f"{proc.stdout}\n{proc.stderr}"
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", combined)
        if m:
            ver = (int(m.group(1)), int(m.group(2)), int(m.group(3)))
            return {
                "version": ".".join(str(x) for x in ver),
                "meets_min_version": ver >= MIN_EASYEDA_CLI_VERSION,
                "min_required": "4.1.70",
            }
        return {"version": "unknown", "meets_min_version": None, "min_required": "4.1.70"}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"version": "unavailable", "error": str(exc), "min_required": "4.1.70"}


def _resolve_index_file(project_path: str | Path) -> Path:
    p = Path(project_path).resolve()
    if p.is_file():
        return p
    idx = sorted(p.glob("*.eprj3"))
    if idx:
        return idx[0]
    return p


def build_bridge_plan(
    project_path: str | Path,
    action: str = "drc",
    mode: str = "auto",
    session_id: str = "session-local",
) -> BridgeCommandPlan:
    """Build (and optionally execute) an lceda-pro CLI plan."""
    if action not in (*EDA_JS_SNIPPETS.keys(), "doc-api"):
        valid = ", ".join(sorted([*EDA_JS_SNIPPETS.keys(), "doc-api"]))
        raise ValueError(f"Unknown bridge action '{action}'. Valid: {valid}")

    detected = detect_easyeda_cli()
    if mode == "auto":
        effective_mode = "live" if detected else "mock"
    elif mode in ("live", "mock"):
        effective_mode = mode
    else:
        raise ValueError(f"Unknown mode '{mode}'. Expected auto|live|mock.")

    binary = detected or "lceda-pro"
    idx_file = _resolve_index_file(project_path)

    if action == "doc-api":
        commands = [[binary, "doc", "api"]]
    else:
        js_code = EDA_JS_SNIPPETS[action]
        commands = [
            [binary, "open", str(idx_file)],
            [binary, "invoke", "--session", session_id, "--code", js_code],
        ]

    notes = (
        f"Detected local EasyEDA Pro CLI binary at {detected}."
        if detected
        else "EasyEDA Pro desktop CLI binary (lceda-pro / easyeda-pro) not found on PATH; using explicit headless mock transport backed by deterministic eprj3-guard verification."
    )
    return BridgeCommandPlan(
        mode=effective_mode,
        binary=binary,
        project_path=str(idx_file),
        action=action,
        commands=commands,
        executed=False,
        ok=True,
        notes=notes,
    )


def execute_bridge_plan(
    project_path: str | Path,
    action: str = "drc",
    mode: str = "auto",
    timeout_sec: int = 30,
) -> BridgeCommandPlan:
    """Execute lceda-pro CLI commands in live mode, or deterministic local check in mock mode."""
    plan = build_bridge_plan(project_path, action=action, mode=mode)

    if plan.mode == "live":
        if not detect_easyeda_cli():
            plan.ok = False
            plan.executed = False
            plan.output = {
                "error": "Requested --mode live but lceda-pro/easyeda-pro binary is not installed."
            }
            return plan

        step_outputs: list[dict[str, Any]] = []
        session_id = "session-local"
        for idx, cmd in enumerate(plan.commands):
            actual_cmd = [session_id if c == "session-local" else c for c in cmd]
            proc = subprocess.run(
                actual_cmd,
                capture_output=True,
                text=True,
                timeout=timeout_sec,
                check=False,
            )
            stdout = proc.stdout.strip()
            parsed: Any = stdout
            try:
                parsed = json.loads(stdout) if stdout else {}
                if idx == 0 and isinstance(parsed, dict) and parsed.get("session"):
                    session_id = str(parsed["session"])
            except json.JSONDecodeError:
                pass
            step_outputs.append(
                {
                    "cmd": actual_cmd,
                    "returncode": proc.returncode,
                    "stdout": parsed,
                    "stderr": proc.stderr.strip(),
                }
            )
            if proc.returncode != 0:
                plan.ok = False
                break
        plan.executed = True
        plan.output = {"steps": step_outputs}
        return plan

    # Explicit headless mock mode: backed by real deterministic eprj3-guard parsing & verification
    plan.executed = True
    if action == "doc-api":
        plan.output = {
            "transport": "mock",
            "supported_apis": [
                "eda.sch_Drc.check",
                "eda.pcb_Drc.check",
                "eda.pcb_ManufactureData.getGerberFile",
                "eda.pcb_ManufactureData.getBomFile",
                "eda.pcb_ManufactureData.getPickAndPlaceFile",
            ],
        }
        return plan

    proj = parse_eprj3_project(project_path)
    report = verify_project(proj)
    plan.ok = report.passed
    plan.output = {
        "transport": "mock",
        "project_name": report.project_name,
        "action": action,
        "passed": report.passed,
        "error_count": report.error_count,
        "warning_count": report.warning_count,
        "summary_by_category": report.summary_by_category,
    }
    return plan
