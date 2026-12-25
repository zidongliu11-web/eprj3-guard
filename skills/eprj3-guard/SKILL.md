---
name: eprj3-guard
description: Deterministic EasyEDA Pro (.eprj3) pre-tapeout verifier (ERC/SYNC/JLCPCB DFM/BOM), semantic Git diff & 3-way merge, lceda-pro CLI bridge, and MCP toolset.
---

# eprj3-guard Skill (Google Antigravity / MCP)

Use `eprj3-guard` whenever inspecting, verifying, diffing, merging, or preparing a **嘉立创EDA专业版 (EasyEDA Pro) `.eprj3`** hardware project for JLCPCB PCB/SMT manufacturing.

## Recommended Workflow

1. **Inspect project structure**:
   ```bash
   PYTHONPATH=src python3 -m eprj3_guard inspect <project_dir>
   ```
2. **Run deterministic pre-tapeout gate (ERC + SYNC + DFM + BOM)**:
   ```bash
   PYTHONPATH=src python3 -m eprj3_guard verify <project_dir> --profile jlc-2layer-standard --trace-log artifacts_out/audit.jsonl
   ```
   - Exit `0`: ready for manufacturing.
   - Exit `2`: blocking errors found; inspect `rule_id` (`ERC-*`, `SYNC-*`, `DFM-*`, `BOM-*`, `SCHEMA-*`) and remediate before tapeout.
   - Add `--gemini-dry-run` (offline) or `--gemini` (with `GEMINI_API_KEY`) for prioritized remediation checklists.
3. **Review or merge Git hardware branches**:
   ```bash
   PYTHONPATH=src python3 -m eprj3_guard diff <left_dir> <right_dir>
   PYTHONPATH=src python3 -m eprj3_guard merge <base_dir> <ours_dir> <theirs_dir> --output <merged_dir>
   ```
4. **Export variant-aware JLCPCB SMT BOM**:
   ```bash
   PYTHONPATH=src python3 -m eprj3_guard bom <project_dir> --variant Default --format csv --output artifacts_out/bom.csv
   ```
5. **Bridge to local EasyEDA Pro desktop CLI (`lceda-pro`)**:
   ```bash
   PYTHONPATH=src python3 -m eprj3_guard bridge <project_dir> --action export-all --mode auto
   ```

## MCP Server Configuration (Google Antigravity)

```json
{
  "mcpServers": {
    "eprj3-guard": {
      "command": "python3",
      "args": ["-m", "eprj3_guard", "mcp"],
      "env": {
        "PYTHONPATH": "/Users/zidongliu/Projects/ai-competitions/jlc-eda-ai-ecosystem/src"
      }
    }
  }
}
```
