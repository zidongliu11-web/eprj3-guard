# eprj3-guard：嘉立创EDA `.eprj3` 确定性工程验收、Git 语义合并 CLI & AI Agent MCP Server

> **#嘉立创EDA AI生态热身赛**  
> **申报赛道（单赛道声明）**：**AI Agent 赛道**（依据赛事“每参赛者仅可选择一个赛道参赛”规则，主申 AI Agent 赛道；底层由零依赖确定性 `.eprj3` CLI/MCP 引擎驱动，原生支持 **Google Antigravity MCP 宿主 + Google Gemini API** 闭环检验与受控修复，并附带可复现的多轮 Agent 运行日志 [`examples/agent_session_gemini_antigravity.md`](examples/agent_session_gemini_antigravity.md)）。  
> **报名与提交前提示**：请在提交前于本地手动安装并打开最新版 **嘉立创EDA专业版** 客户端（`>= V4.1.70`，`eprj3-guard bridge` 自动探测 `LCEDA_PRO_PATH`、macOS `/Applications/JLCEDA Pro.app/Contents/MacOS/lceda-pro` 及 `PATH`）。

`eprj3-guard` 是面向 **嘉立创EDA专业版（EasyEDA Pro）** 新一代文件夹化工程格式 `.eprj3`（`.eprj3` 索引、`.esch2` 原理图、`.epcb2` PCB、`.ecfg` 规则、`.evar` 装配变体）与 `lceda-pro` CLI 的确定性硬件工程工具套件。

---

## 一、 解决的核心工程痛点

1. **投板前确定性门禁（ERC + SYNC + JLCPCB DFM + BOM）**：
   - 无需打开重型 GUI，即可在本地终端、Git pre-commit 或 CI 中对 `.eprj3` 工程执行 **原理图电气规则（ERC）**、**原理图↔PCB 网表与封装一致性（SYNC）**、**嘉立创 2 层/4 层/高精度工艺 2D 几何 DFM 校验**（含真实 2D 线段-线段/线段-焊盘欧氏间距、板边安全距、锐角酸阱检测）以及 **变体感知 LCSC BOM 校验**。
2. **Git 硬件协作的语义级 Diff & 3-Way Merge**：
   - 针对 `.esch2` / `.epcb2` 的 `{outer} || {inner}` 日志序列结构，按对象 `id`（UUID）和字段语义执行对比与三方合并；自动合并非重叠器件与同器件不同字段修改并单调递增 `ticket`，对真正的同字段冲突精准拦截并输出结构化冲突报告。
3. **AI Agent 宿主与 `lceda-pro` CLI 双向集成**：
   - 内置零依赖 **JSON-RPC 2.0 MCP Server**（6 个工具）与 **Google Antigravity `SKILL.md`**；
   - 提供 `lceda-pro` / `easyeda-pro` CLI 桥接层（`open` / `invoke` 执行 `eda.*` API，无桌面二进制时自动切换为显式 `mock` 干跑模式）；
   - 提供可选的 **Google Gemini API** 修复建议器（`--gemini` / `--gemini-dry-run`），并支持将每次校验与合并记录写入 JSONL 审计日志（`--trace-log`）。

---

## 二、 系统架构

```mermaid
flowchart LR
    A[".eprj3 工程目录\n(.eprj3/.esch2/.epcb2/.ecfg/.evar)"] --> B["parser.py\n|| 日志序列解析与写回"]
    B --> C["verifier.py\nERC + SYNC + 2D DFM + BOM"]
    B --> D["diff_merge.py\n语义 Diff 与 3-Way Merge"]
    C --> E["cli.py\nCLI / CI 退出码 / JSONL 审计"]
    D --> E
    C --> F["mcp_server.py\nJSON-RPC 2.0 MCP Server"]
    D --> F
    E --> G["easyeda_bridge.py\nlceda-pro open/invoke 桥接"]
    C -. 可选 .-> H["gemini_advisor.py\nGoogle Gemini 修复建议"]
```

---

## 三、 目标验收表（Acceptance Criteria）

| 编号 | 验收场景 / 测试案例 | 运行命令 | 预期输入 | 预期输出与验收标准 | 实测状态 |
| :---: | :--- | :--- | :--- | :--- | :---: |
| **T1** | **Case 1**：正常 2 层 USB-C 5V→3.3V Buck 工程（含 `LowCost_NoLED` 装配变体） | `PYTHONPATH=src python3 -m eprj3_guard verify fixtures/case1_usb_c_buck_clean` | 10 器件完整原理图 + 2 层 PCB + `.ecfg` + `.evar` | **PASS**（`0 ERROR, 0 WARNING`，退出码 `0`）；`bom --variant LowCost_NoLED` 将 `D1` 标为 `DNP=YES` | ✅ PASS |
| **T2** | **Case 2**：ESP32-S3 传感器节点（注入 14 类真实硬件缺陷） | `PYTHONPATH=src python3 -m eprj3_guard verify fixtures/case2_esp32_dfm_erc_faults --gemini-dry-run` | 含浮空引脚、重号 `R2`、`3V3-GND` 短路、缺去耦电容、PCB 缺件/孤儿件/封装与网表失配、`0.08mm` 线宽、`0.06mm` 间距碰撞、`0.18mm` 过孔、板边越界、锐角酸阱、非法 LCSC 编码 | **FAIL**（精确检出 `14 ERROR, 3 WARNING`，涵盖全部 `ERC/SYNC/DFM/BOM` 规则，退出码 `2`），并输出 15 条按优先级排序的修复步骤 | ✅ PASS |
| **T3** | **Case 3**：STM32F4 Git 协同语义 Diff & 3-Way Merge | `PYTHONPATH=src python3 -m eprj3_guard merge fixtures/case3_stm32_git_merge/base .../ours .../theirs` 与 `.../theirs_clean` | 双方分别新增 `U3`/`J2`、修改 `C1` 不同字段、同时修改 `R1.value`（冲突组） | 冲突组精准报出 `stm-r1.value` 冲突（退出码 `2`）且不丢失 `C1`/`U3`/`J2` 合并；无冲突组返回 `CLEAN`（退出码 `0`）并写出可重新解析的完整 `.eprj3` | ✅ PASS |
| **T4** | **Case 4**：4 层高速以太网板工艺档位敏感性 | `verify fixtures/case4_4layer_highspeed_profile --profile jlc-2layer-standard` vs `jlc-4layer-standard` | `0.10mm` 阻抗线宽 + `0.22mm` 过孔 | 2 层标准工艺下 **FAIL**（触发 `DFM-001` & `DFM-002`，退出码 `2`）；切换 4 层标准工艺后 **PASS**（`0 ERROR`，退出码 `0`） | ✅ PASS |
| **T5** | **Case 5**：损坏 `.esch2` 行 / 空 `.evar` / 缺 `.epcb2` 边界容错 | `PYTHONPATH=src python3 -m eprj3_guard verify fixtures/case5_malformed_boundary` | 含截断 JSON、缺 `||` 分隔符、空变体文件、缺失 PCB 目录 | **绝不崩溃**，保留合法元件 `R1` 并准确报告 `SCHEMA-001` / `SCHEMA-005` / `SCHEMA-008`（退出码 `2`） | ✅ PASS |
| **T6** | **Case 6**：原生 EasyEDA Pro `V4.1.128` 多 `DOCHEAD` 工程（含行尾 `\|`、`\|\|\|` 墓碑、`ATTR parentId`、`PAD_NET`、`mil` 单位、`\|\|` `.ecfg`） | `verify fixtures/case6_native_easyeda_v3/clean`、`faulty` 与 `merge clean branch_ours branch_theirs` | 原生 `4.1.128` 语法 + 多段重复 `META`/`e1` ID + `3.0 mil` 细线 / `7.0 mil` 过孔 | `clean` 零解析警告 **PASS**（exit `0`）；`faulty` 精准检出 `DFM-001/002` 与 `BOM-002`（exit `2`）；3-Way Merge 按 `(section_uuid, type, id)` 合并且不丢失任何 `DOCHEAD` 符号段 | ✅ PASS |
| **T7** | **AI Agent MCP 闭环修复演示**（Google Antigravity MCP + Google Gemini） | `python3 scripts/run_agent_workflow_demo.py --dry-run --out-dir examples` | `case6_native_easyeda_v3/faulty`（5 ERROR） | 经由真实 JSON-RPC 2.0 MCP 6 轮调用完成 `inspect -> verify(5 ERROR) -> Gemini 诊断 -> 受控写回 -> verify(0 ERROR PASS)` 并落盘 `.md`/`.jsonl` 日志 | ✅ PASS |

---

## 四、 快速开始与一键复现

### 环境要求
- **Python 3.10+**（纯标准库核心，**零外部第三方依赖**，内存占用 `< 100 MB`，macOS / Linux / Windows 通用）
- 可选：最新版嘉立创EDA专业版桌面端（用于 `--mode live` 调用 `lceda-pro` CLI）；可选：`GEMINI_API_KEY`（用于 `--gemini` 实时调用 Google Gemini API）

### 一键运行全量测试与 6 个 `.eprj3` 案例（及自动生成 1080p 演示视频）
```bash
git clone https://github.com/zidongliu11-web/eprj3-guard
cd eprj3-guard
bash scripts/reproduce_all.sh

# 一键自动生成 1080p H.264 真实命令执行演示视频（输出至 demo_out/eprj3_guard_demo.mp4）
python3 scripts/record_demo_video.py
```

### 常用 CLI 命令示例
```bash
# 1. 查看工程结构
PYTHONPATH=src python3 -m eprj3_guard inspect fixtures/case1_usb_c_buck_clean

# 2. 运行投板前全量校验（输出 JSON 并记录审计日志）
PYTHONPATH=src python3 -m eprj3_guard verify fixtures/case2_esp32_dfm_erc_faults \
  --format json --gemini-dry-run --trace-log artifacts_out/audit.jsonl

# 3. 导出指定装配变体的嘉立创 SMT BOM
PYTHONPATH=src python3 -m eprj3_guard bom fixtures/case1_usb_c_buck_clean \
  --variant LowCost_NoLED --format csv --output artifacts_out/bom.csv

# 4. 语义级 Diff 与 3-Way Merge
PYTHONPATH=src python3 -m eprj3_guard diff \
  fixtures/case3_stm32_git_merge/base fixtures/case3_stm32_git_merge/ours

PYTHONPATH=src python3 -m eprj3_guard merge \
  fixtures/case3_stm32_git_merge/base \
  fixtures/case3_stm32_git_merge/ours \
  fixtures/case3_stm32_git_merge/theirs_clean \
  --output artifacts_out/merged_stm32

# 5. 启动标准 MCP Server（供 Google Antigravity / AI Agent 宿主调用）
PYTHONPATH=src python3 -m eprj3_guard mcp
```

---

## 五、 接入 Google Antigravity（MCP + Skill）

项目内已附带标准 Skill 文档 [`skills/eprj3-guard/SKILL.md`](skills/eprj3-guard/SKILL.md)，并在任意支持 MCP 的客户端（如 Google Antigravity）中按如下配置即可直接调用 6 个硬件工程工具：

```json
{
  "mcpServers": {
    "eprj3-guard": {
      "command": "python3",
      "args": ["-m", "eprj3_guard", "mcp"],
      "env": {
        "PYTHONPATH": "<repo_root>/src"
      }
    }
  }
}
```

---

## 六、 仓库目录结构

```text
.
├── README.md                           # 本说明文档（含 #嘉立创EDA AI生态热身赛 与目标验收表）
├── LICENSE                             # Apache-2.0 开源协议
├── pyproject.toml                      # 标准 Python 包配置（eprj3-guard 入口）
├── docs/
│   ├── ARCHITECTURE.md                 # 模块边界与 CI 退出码契约
│   └── DEMO_SCRIPT.md                  # 2-3 分钟录屏演示脚本
├── skills/
│   └── eprj3-guard/SKILL.md            # Google Antigravity Skill 规范
├── scripts/
│   └── reproduce_all.sh                # 一键全量复现与验收脚本
├── src/eprj3_guard/
│   ├── models.py                       # .eprj3 / 校验结果 / Diff & Merge 数据模型
│   ├── parser.py                       # .eprj3 目录与 || 日志序列解析/写回器
│   ├── verifier.py                     # ERC + SYNC + 2D 几何 DFM + 变体 BOM 引擎
│   ├── diff_merge.py                   # 语义 Diff 与 3-Way Merge 引擎
│   ├── easyeda_bridge.py               # lceda-pro / easyeda-pro CLI 桥接器
│   ├── mcp_server.py                   # 标准 JSON-RPC 2.0 MCP stdio 服务
│   ├── gemini_advisor.py               # 可选 Google Gemini API 修复建议器
│   └── cli.py                          # CLI 主入口与 JSONL 审计追踪
├── fixtures/                           # 5 个可运行的真实结构 .eprj3 测试工程
│   ├── case1_usb_c_buck_clean/
│   ├── case2_esp32_dfm_erc_faults/
│   ├── case3_stm32_git_merge/
│   ├── case4_4layer_highspeed_profile/
│   └── case5_malformed_boundary/
└── tests/                              # 16 项单元测试与端到端集成测试
    ├── test_parser.py
    ├── test_verifier.py
    ├── test_diff_merge.py
    └── test_integrations.py
```
