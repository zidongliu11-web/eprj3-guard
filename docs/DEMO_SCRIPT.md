# 演示视频录屏脚本与自动生成指南（无需出镜）

> 对应赛事提交要求：`使用场景` / `操作演示` / `完成情况`  
> **一键自动生成 1080p MP4 演示视频**（全程执行真实 CLI / MCP 命令，零硬编码输出）：
> ```bash
> python3 scripts/record_demo_video.py
> # 生成 demo_out/eprj3_guard_demo.mp4 (1920x1080 H.264 yuv420p, ~77s)
> ```

## 1. 使用场景（0:00 – 0:30）
- 展示痛点：硬件工程师与 AI Agent 在协同编辑嘉立创EDA专业版 `.eprj3` 文件夹工程时，常遇到三大问题：
  1. 原理图与 PCB 封装/网表不同步、嘉立创 2 层/4 层工艺线宽/过孔/间距超标，直到上传打样才报错返工；
  2. Git 多分支修改 `.esch2` / `.epcb2` 时，基于纯文本行号的合并容易冲突或破坏 `ticket` 一致性；
  3. AI Agent 缺乏确定性的底层规则校验与 MCP 工具闭环。

## 2. 操作演示（0:30 – 2:15）
1. **一键全量验收**：终端执行 `bash scripts/reproduce_all.sh`，展示 16 项单测 0.1s 全部通过。
2. **故障拦截与修复建议**：
   - 运行 `PYTHONPATH=src python3 -m eprj3_guard verify fixtures/case2_esp32_dfm_erc_faults --gemini-dry-run`
   - 展示一次性检出 14 个 ERROR + 3 个 WARNING（浮空引脚、3V3-GND 短路、原理图缺件/封装不一致、0.08mm 细线、0.06mm 间距碰撞、0.18mm 过孔、锐角酸阱、非法 LCSC 编码）并返回 CI 阻断码 `exit 2`。
3. **Git 语义 3-Way Merge**：
   - 运行 `merge` 对比 `base/ours/theirs`，展示精准拦截 `R1.value` 冲突（`4.7k` vs `2.2k`），同时自动合并 `C1` 不冲突字段与双方新增器件 `U3`/`J2`。
4. **工艺配置切换与 MCP 集成**：
   - 展示 `case4` 在 `jlc-2layer-standard` 下阻断、切换 `jlc-4layer-standard` 后绿灯通过；
   - 展示在 Google Antigravity 中挂载 `eprj3-guard` MCP Server 调用 `eprj3_verify` 与 `easyeda_cli_plan`。

## 3. 完成情况（2:15 – 2:45）
- 展示 `artifacts_out/reproduce_trace.jsonl` 审计日志与 `case1_lowcost_bom.csv` 变体 BOM；
- 总结：**零外部重依赖、5 个可运行 `.eprj3` 工程案例、16 项自动化测试 100% 通过、同时支持纯工具生态 CLI/CI 门禁与 Google Antigravity + Gemini AI Agent 闭环。**
