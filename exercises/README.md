# exercises/ — 动手实验（双轨实战体系）

每个实验是一个独立目录 `exercises/<domain>/<slug>/`，结构与字段见 [docs/CONTENT_SPEC.md](../docs/CONTENT_SPEC.md) §3，模板见 `templates/exercise/`。**全部 16 个实验仅依赖 Python 3.9+ 标准库**，使用确定性 `ScriptedLLM` 或离线数据集，无需 API Key 即可在 CI 与本地秒级验证。

## 轨道 A：核心机制从零实现（Build-from-Scratch · 11 个）

从零手写 AI / Agent / RAG / Eval / Inference 核心机制，彻底打破框架黑盒：

| ID | 内容 | 绑定主题 | 难度 / 时长 |
|---|---|---|---|
| `ex.agent.mini-loop` | 最小 Agent 循环：工具调用、并行执行、结果回填、错误回填与步数上限 | `agent.loop`, `agent.tool-use` | 2 / 45 分钟 |
| `ex.agent.mini-tool-server` | MCP 风格极简 JSON-RPC 2.0 工具服务器：工具发现、参数校验、协议错与工具错分离 | `agent.mcp`, `agent.tool-use` | 3 / 60 分钟 |
| `ex.agent.mini-harness` | Coding Agent Harness：带行号读文件、精确唯一替换编辑、`deny/ask/allow` 权限钩子与保配对历史压缩 | `agent.harness`, `prompt.context-engineering` | 3 / 60 分钟 |
| `ex.agent.subagent-handoff` | 主从 Agent 上下文隔离派发：只读权限剥离、结构化有界 JSON 摘要回传与并发保序，量化对比污染率 | `agent.multi-agent`, `prompt.context-engineering` | 3 / 60 分钟 |
| `ex.rag.naive-to-hybrid` | 内置语料上实现 BM25、稠密检索与 RRF 融合，用 Recall@k 对比三种方案 | `rag.retrieval`, `rag.evaluation` | 3 / 60 分钟 |
| `ex.rag.agentic-multihop` | Agentic 多跳检索闭环：子查询拆解、跨跳去重合并、证据自评早停、重复查询停滞熔断与拒答 | `rag.agentic-rag`, `rag.query-transform` | 3 / 60 分钟 |
| `ex.prompt.injection-defense` | 邮件助手三层纵深防御：分隔符 Spotlighting、工具/域名策略层与污点追踪，打印 7×5 攻防矩阵 | `prompt.injection`, `agent.safety` | 3 / 60 分钟 |
| `ex.prompt.schema-repair-loop` | 结构化输出严格 JSON Schema 校验器、四类失败分诊（拒答/截断/语法/业务规则）与定向错误回填修复循环 | `prompt.structured-output` | 2 / 50 分钟 |
| `ex.eval.judge-agreement` | 评委与人工一致率、Cohen's kappa、位置偏差量化与双向交换顺序去偏 | `eval.llm-as-judge`, `eval.llm-eval` | 2 / 45 分钟 |
| `ex.eval.trajectory-grader` | Agent 轨迹评测器：终态子集断言、同实体偏序工具契约、死循环与 A-B-A-B 震荡检测、无偏 `pass@k` / `pass^k` | `eval.agent-eval` | 3 / 55 分钟 |
| `ex.llm.kv-cache-budget` | MHA/GQA KV Cache 显存计算、TP 并发 Batch 上限、Roofline Prefill/Decode 延迟估算与 Prompt Cache 成本账本 | `llm.inference-optimization`, `infra.cost-latency` | 3 / 55 分钟 |

## 轨道 B：真实生产故障排障沙盒（Broken-System Debugging · 5 个）

不同于填空题，`starter/` 提供**结构完整、基准正常路径通过、但暗藏 3 处真实线上隐患**的故障系统与事故日志（`incident_log.txt` / `incident_report.txt`），要求结合日志与测试定位根因并做最小化修复：

| ID | 模拟的真实线上 P1 事故 | 绑定主题 | 难度 / 时长 |
|---|---|---|---|
| `ex.agent.debug-runaway-loop` | 线上 Agent 异常吞没重试、连续同参死循环烧穿预算、50KB 日志冲垮 `messages[0]` 系统安全提示 | `agent.loop`, `agent.safety` | 3 / 55 分钟 |
| `ex.agent.debug-confused-deputy` | 双 MCP Server 发生同名工具影子覆盖、工具描述漂移投毒与外部工单诱导跨服务窃密外泄 | `agent.mcp`, `agent.safety` | 4 / 60 分钟 |
| `ex.rag.debug-recall-collapse` | 知识库升级后离线 `Recall@5` 从 `0.85` 暴跌至 `0.42`（Markdown 表格/代码硬切、RRF 覆盖与 0-based 偏移、多轮实体丢失） | `rag.chunking`, `rag.retrieval`, `rag.query-transform` | 3 / 60 分钟 |
| `ex.eval.debug-inflated-judge` | LLM-as-a-Judge 离线胜率虚高至 `87.5%` 误放行上线（固定位置偏差、无 Rubric 冗长偏好、Few-shot 与评测集近重复泄露），修复后还原真实 `37.5%` | `eval.llm-as-judge`, `eval.llm-eval` | 3 / 55 分钟 |
| `ex.infra.debug-cache-thrashing` | 12 轮 Coding Agent 会话 Prompt Cache 命中率跌至 `0%`、TTFT 飙升、费用翻近 5 倍（动态头、无序工具、原地改历史），修复后命中率升至 `87%` | `infra.cost-latency`, `prompt.context-engineering` | 3 / 55 分钟 |

## 怎么做

**在 Claude Code / Coding Agent 中**：运行 `/learn <主题>` 或 `/interview type=coding`，导师/面试官会将对应实验的 `starter/` 和 `tests/` 复制到 `learner/workspace/<实验ID>/`，引导你定位根因并跑通测试。

**自己动手**：

```bash
mkdir -p learner/workspace/ex.infra.debug-cache-thrashing && \
  cp -R exercises/infra/debug-cache-thrashing/starter/. exercises/infra/debug-cache-thrashing/tests \
  learner/workspace/ex.infra.debug-cache-thrashing/
```

```bash
cd learner/workspace/ex.infra.debug-cache-thrashing && python3 -m unittest discover -s tests -t .
```

`solution/` 是参考实现，建议先自己跑通测试或完成排障复盘后再对照。

## 维护与 CI 校验

```bash
python3 tools/lal.py verify-exercises
```

这条命令会在隔离临时目录中逐一验证全部 16 个实验：**`solution/` 必须 100% 通过测试，`starter/` 必须按预期失败**（轨道 B 的健康基线测试在 `starter/` 中保持通过，故障复现测试失败）。CI 在每个 PR 上强制运行同样的检查。
