"""Optional Google Gemini API remediation advisor (strictly Google Gemini ONLY, zero non-Google SDKs)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

from .verifier import VerificationReport

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"


def build_remediation_prompt(report: VerificationReport) -> str:
    """Build a concise, grounded prompt from deterministic eprj3-guard findings."""
    findings_json = json.dumps(
        [f.to_dict() for f in report.findings[:30]],
        ensure_ascii=False,
        indent=2,
    )
    return (
        "You are a senior JLCPCB / EasyEDA Pro (.eprj3) hardware DFM & ERC engineer.\n"
        f"Project: {report.project_name} | Profile: {report.profile} | "
        f"Errors: {report.error_count} | Warnings: {report.warning_count}\n"
        "Given the deterministic verification findings below, output a prioritized, "
        "step-by-step remediation checklist in Chinese with exact record_id / designator "
        "references and concrete EasyEDA Pro actions.\n\n"
        f"Findings JSON:\n{findings_json}\n"
    )


def generate_gemini_advice(
    report: VerificationReport,
    model: str = DEFAULT_GEMINI_MODEL,
    dry_run: bool = False,
    api_key: str | None = None,
    timeout_sec: int = 30,
) -> dict[str, Any]:
    """Request remediation advice from Google Gemini API, or return deterministic dry-run payload."""
    prompt = build_remediation_prompt(report)
    if dry_run:
        prioritized = sorted(
            report.findings,
            key=lambda f: (0 if f.severity == "ERROR" else 1, f.category, f.rule_id),
        )
        steps = [
            f"[{f.severity}][{f.rule_id}] {f.designator or f.record_id or f.file}: {f.suggestion or f.message}"
            for f in prioritized[:15]
        ]
        return {
            "provider": "google-gemini",
            "model": model,
            "mode": "dry-run",
            "prompt_chars": len(prompt),
            "remediation_steps": steps,
            "note": "Offline deterministic dry-run (no network call made). Set GEMINI_API_KEY and omit --gemini-dry-run for live Google Gemini API inference.",
        }

    key = (api_key or os.environ.get("GEMINI_API_KEY", "")).strip()
    if not key:
        return {
            "provider": "google-gemini",
            "model": model,
            "mode": "skipped",
            "error": "GEMINI_API_KEY is not set. Pass --gemini-dry-run for offline deterministic remediation.",
        }

    url = f"{GEMINI_API_BASE}/{model}:generateContent?key={key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1024},
    }
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        text = ""
        candidates = body.get("candidates") or []
        if candidates:
            parts = candidates[0].get("content", {}).get("parts", [])
            text = "".join(str(p.get("text", "")) for p in parts)
        return {
            "provider": "google-gemini",
            "model": model,
            "mode": "live",
            "advice_markdown": text.strip(),
        }
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        return {
            "provider": "google-gemini",
            "model": model,
            "mode": "error",
            "error": f"Google Gemini API request failed: {exc}",
        }
