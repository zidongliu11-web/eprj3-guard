# eprj3-guard 架构与模块契约设计 (Architecture Specification)

## 1. 目标与边界

`eprj3-guard` 面向 **嘉立创EDA专业版（EasyEDA Pro）** 的新一代文件夹化工程格式 `.eprj3`（包含 `.esch2` / `.epcb2` / `.ecfg` / `.evar` / `.epan2`）与 `lceda-pro` / `easyeda-pro` CLI，提供零外部重依赖、完全确定性的硬件工程基础设施：

1. **核心层（纯确定性，零 LLM 依赖）**：
   - `.eprj3` 目录与 `||` 日志序列格式（`{outer} || {inner}`）的容错解析与序列化写回；
   - 原理图 ERC、原理图↔PCB 网表一致性（SYNC）、嘉立创工艺 DFM 几何校验（含 2D 线段/焊盘欧氏间距与锐角酸阱检测）、变体感知 BOM 聚合校验；
   - 面向 Git 协作的语义级 Diff 与 3-Way Merge（自动合并非冲突字段并推进 `ticket`，精准拦截同对象同字段冲突并输出可追溯日志）。
2. **集成层（工具生态 & AI Agent 双向兼容）**：
   - `lceda-pro` / `easyeda-pro` CLI 桥接器（支持真实会话 `open`/`invoke` 执行与无 GUI 环境的显式 `mock` 干跑测试）；
   - 标准 JSON-RPC 2.0 **MCP Server**（stdio），可直接接入 Google Antigravity 等 AI 助手；
   - 可选的 Google Gemini API 修复建议器（`--gemini`，默认关闭，支持 `--dry-run` 离线验证）。

## 2. 数据流与模块边界

```mermaid
flowchart LR
    A[".eprj3 Project Folder\n(.eprj3 / .esch2 / .epcb2 / .ecfg / .evar)"] --> B["parser.py\nLog-Document Parser"]
    B --> C["models.py\nTyped EDA IR"]
    C --> D["verifier.py\nERC + SYNC + DFM + BOM"]
    C --> E["diff_merge.py\nSemantic Diff & 3-Way Merge"]
    D --> F["cli.py\nJSON / Markdown / CI Exit Codes"]
    E --> F
    D --> G["mcp_server.py\nJSON-RPC 2.0 MCP Tools"]
    E --> G
    F --> H["easyeda_bridge.py\nlceda-pro open/invoke Adapter"]
    D -. optional .-> I["gemini_advisor.py\nGoogle Gemini Remediation"]
```

## 3. 退出码与 CI 契约

| Exit Code | 含义 |
| :---: | :--- |
| `0` | 检查通过（0 ERROR）或命令正常完成（无合并冲突） |
| `2` | 发现确定性校验 `ERROR` 或 3-Way Merge 存在未解决冲突（适合 GitHub Actions / GitLab CI 门禁阻断） |
| `1` | 参数错误或运行异常 |

## 4. 内存与性能预算

- 纯 Python 标准库核心，无 PyTorch/重型二进制依赖；
- 单工程解析与全量 ERC/SYNC/DFM/BOM 校验内存峰值 `< 100 MB`，延迟 `< 50 ms`（在 Apple M5 16GB macOS 上轻松满足 `<= 4GB` 约束）。
