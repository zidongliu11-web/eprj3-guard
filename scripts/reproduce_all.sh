#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"
export PYTHONPATH="$ROOT_DIR/src"
OUT_DIR="$ROOT_DIR/artifacts_out"
mkdir -p "$OUT_DIR"
TRACE_LOG="$OUT_DIR/reproduce_trace.jsonl"
rm -f "$TRACE_LOG"

echo "============================================================"
echo " eprj3-guard 一键全量复现与验收脚本 (#嘉立创EDA AI生态热身赛)"
echo "============================================================"

echo ""
echo "[1/9] 运行 20 项单元测试与集成测试..."
python3 -m unittest discover -s tests -v

echo ""
echo "[2/7] Case 1: 正常 2 层 USB-C Buck 工程验收 (期望: PASS, exit 0)..."
python3 -m eprj3_guard verify fixtures/case1_usb_c_buck_clean --trace-log "$TRACE_LOG"
python3 -m eprj3_guard bom fixtures/case1_usb_c_buck_clean --variant LowCost_NoLED --format csv --output "$OUT_DIR/case1_lowcost_bom.csv" >/dev/null
echo "  -> BOM exported to $OUT_DIR/case1_lowcost_bom.csv"

echo ""
echo "[3/7] Case 2: ESP32-S3 故障注入工程验收 (期望: 检出 14 ERROR / 3 WARNING, exit 2)..."
set +e
python3 -m eprj3_guard verify fixtures/case2_esp32_dfm_erc_faults --gemini-dry-run --trace-log "$TRACE_LOG"
RC_C2=$?
set -e
if [ "$RC_C2" -ne 2 ]; then
  echo "ERROR: Expected exit code 2 for Case 2, got $RC_C2"
  exit 1
fi
echo "  -> Verified CI gate exit code = $RC_C2 (PASS)"

echo ""
echo "[4/7] Case 3: STM32F4 Git 语义 Diff 与 3-Way Merge (冲突拦截 + 无冲突自动合并)..."
python3 -m eprj3_guard diff fixtures/case3_stm32_git_merge/base fixtures/case3_stm32_git_merge/ours
set +e
python3 -m eprj3_guard merge fixtures/case3_stm32_git_merge/base fixtures/case3_stm32_git_merge/ours fixtures/case3_stm32_git_merge/theirs --trace-log "$TRACE_LOG"
RC_C3_CONFLICT=$?
set -e
if [ "$RC_C3_CONFLICT" -ne 2 ]; then
  echo "ERROR: Expected exit code 2 for conflicting merge, got $RC_C3_CONFLICT"
  exit 1
fi
python3 -m eprj3_guard merge fixtures/case3_stm32_git_merge/base fixtures/case3_stm32_git_merge/ours fixtures/case3_stm32_git_merge/theirs_clean --output "$OUT_DIR/merged_stm32" --trace-log "$TRACE_LOG"

echo ""
echo "[5/7] Case 4: 4 层高速板工艺切换测试 (2L FAIL -> 4L PASS)..."
set +e
python3 -m eprj3_guard verify fixtures/case4_4layer_highspeed_profile --profile jlc-2layer-standard >/dev/null
RC_C4_2L=$?
set -e
if [ "$RC_C4_2L" -ne 2 ]; then
  echo "ERROR: Expected exit code 2 under jlc-2layer-standard, got $RC_C4_2L"
  exit 1
fi
python3 -m eprj3_guard verify fixtures/case4_4layer_highspeed_profile --profile jlc-4layer-standard --trace-log "$TRACE_LOG"

echo ""
echo "[6/7] Case 5: 损坏/边界输入容错测试 (不崩溃, 报告 SCHEMA 错误, exit 2)..."
set +e
python3 -m eprj3_guard verify fixtures/case5_malformed_boundary --trace-log "$TRACE_LOG"
RC_C5=$?
set -e
if [ "$RC_C5" -ne 2 ]; then
  echo "ERROR: Expected exit code 2 for malformed boundary case, got $RC_C5"
  exit 1
fi

echo ""
echo "[7/9] Case 6: 原生 EasyEDA Pro V4.1.128 语法 (行尾 | / ||| 墓碑 / mil 单位 / 多 DOCHEAD 合并)..."
python3 -m eprj3_guard verify fixtures/case6_native_easyeda_v3/clean --trace-log "$TRACE_LOG"
set +e
python3 -m eprj3_guard verify fixtures/case6_native_easyeda_v3/faulty --trace-log "$TRACE_LOG"
RC_C6=$?
set -e
if [ "$RC_C6" -ne 2 ]; then
  echo "ERROR: Expected exit code 2 for Case 6 faulty, got $RC_C6"
  exit 1
fi
python3 -m eprj3_guard merge fixtures/case6_native_easyeda_v3/clean fixtures/case6_native_easyeda_v3/branch_ours fixtures/case6_native_easyeda_v3/branch_theirs --output "$OUT_DIR/merged_native_v3" --trace-log "$TRACE_LOG"

echo ""
echo "[8/9] AI Agent 闭环修复演示 (Google Antigravity MCP + Google Gemini)..."
python3 scripts/run_agent_workflow_demo.py --dry-run

echo ""
echo "[9/9] MCP Server JSON-RPC 2.0 握手 + EasyEDA Pro CLI Bridge 验收..."
printf '{"jsonrpc":"2.0","id":1,"method":"initialize"}\n{"jsonrpc":"2.0","id":2,"method":"tools/list"}\n' | python3 -m eprj3_guard mcp >/dev/null
python3 -m eprj3_guard bridge fixtures/case1_usb_c_buck_clean --action drc --mode mock

echo ""
echo "============================================================"
echo " ALL 9 VERIFICATION STAGES PASSED! Trace log: $TRACE_LOG"
echo "============================================================"
