# learn-agent-with-ai

**和 AI 一起学 AI。** 一个专为 Coding Agent（Claude Code / Cursor / Codex / Gemini CLI）设计的 **Harness-Native** AI / Agent 工程学习、生产故障排障与模拟面试操作系统。

不需要配置数据库，不需要安装第三方 Python 包，直接克隆后在你的 Coding Agent 里“运行”整个仓库，走完 **「岗位差距诊断 → 工程手册分块教学 → 双轨纯标准库实验/排障沙盒 → 上下文隔离盲评面试 → SM-2 记忆复习」** 闭环。

> **v2.0（Core-First 内核版）**：覆盖 **4 大岗位**（Agent 工程师、大模型应用工程师、大模型算法工程师、AI Infra 工程师）与 30 天路径 · **59 篇工程手册**（36 篇主航道内置反模式代码对照与工程量级表） · **175 道 10 分制 Rubric 面试题**（含 **18 道定量系统设计题**、**13 道实战编码/排障题**、**91 道三段式深水区追问探针**） · **16 个纯 Python 标准库实验与生产故障排障沙盒**（339 个自动化单测，CI 强验证） · 评分员通过 **30 题 112 条对抗用例盲评校准（97% 区间命中，0 顺序违例）**。

---

## 为什么不是又一个静态八股仓库？

| 维度 | 传统静态面经 / 裸聊大模型 | `learn-agent-with-ai`（v2.0） |
|---|---|---|
| **动手与排障** | 只能纸上谈兵背概念，没有可验收的代码环境 | **16 个零依赖纯标准库实验**（11 个核心机制从零实现 + 5 个模拟真实 P1 事故的**生产故障排障沙盒**），339 个 `unittest` 自动验收 |
| **追问与反注水盲评** | 面试官容易被长文堆砌黑话糊弄，追问停在表面 | 主对话面试官绝不打分，由**上下文物理隔离的 `grader` 子代理**按 10 分制 Rubric + 深水区追问锚点盲评；**黑话堆砌 6/6 压至 0.10–0.20，追问露馅 6/6 封顶 ≤0.50，实战大白话 6/6 获满分** |
| **确定性底座与保鲜** | 无进度记忆、无防泄题、静态内容三个月过时 | 零依赖纯标准库 CLI `tools/lal.py` 实现事件溯源、7 天防泄题、SM-2 复习排期、按波动率分级的保鲜审计与上游信源巡检 |

---

## 快速开始

唯一运行要求：**Python 3.9+**（macOS / Linux 自带，零第三方依赖）。

```bash
git clone https://github.com/Transcendo/learn-agent-with-ai.git
cd learn-agent-with-ai && claude
```

在 Claude Code 中直接输入（Codex / Cursor / Gemini CLI 用户直接用自然语言说“开始学习 Agent Harness”或“来一场 Agent 编码排障面试”即可，它们会自动读取 [AGENTS.md](AGENTS.md)）：

| 命令 | 作用 |
|---|---|
| `/learn` | 继续学习路径中的下一个主题（首次使用自动建档与可选入学测评） |
| `/learn agent.harness` | 学习指定主题或关键词（如 `/learn Prompt Cache 排障`） |
| `/interview` | 按目标岗位开启 45–60 分钟混合模拟面试（含概念、定量设计、项目深挖与编码排障） |
| `/interview type=coding focus=agent` | 专攻 Agent 方向动手编码与故障排障沙盒面试 |
| `/interview type=design` | 专攻带定量工程账本的系统设计面试 |
| `/recall` | 基于 SM-2 间隔重复复习到期题目 |
| `/progress` | 查看岗位就绪度、薄弱主题差距与距面试日所需每日时长 |

### 真实运行时闭环示例（排障沙盒 + 隔离盲评）

```text
> /interview type=coding focus=infra
[lal.py pick] 选中 q.infra.0016 [coding/D3] 修复多轮 Agent 会话 Prompt Cache 抖动（关联 ex.infra.debug-cache-thrashing）
[面试官] 已将故障现场复制到 learner/workspace/ex.infra.debug-cache-thrashing/。
         运行 demo.py 复现线上 P1 告警：12 轮命中率 0.0%、第 12 轮 TTFT 1225ms、费用翻近 5 倍。
         请在不丢失任何语义信息的前提下定位并修复全部 3 处根因，跑通 16 个验收测试。

...（你在本地阅读 incident_log.txt、用 demo.py --diffs 逐层修复 3 处前缀失效 Bug，16/16 测试绿灯，命中率 0% → 87%）...

[面试官深水区追问] 为什么修完 Bug 1 后命中率只涨到 16.5%，而三处全修直接飙升到 87%？上下文最终满载压缩时如何避免每轮打穿缓存？
...（面试结束，上下文隔离的 grader 子代理读取题目 Rubric 与深水区踩分点独立输出 JSON 评分，lal.py record 写入事件流与复习队列）...
```

**可选：会话启动自动显示学习状态。** 在本地 `.claude/settings.local.json`（已被 `.gitignore` 忽略）加入：

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "python3 tools/lal.py status" } ] }
    ]
  }
}
```

---

## 双轨实战实验体系（16 个纯 Python 标准库实验 · 339 个单测）

全部实验采用确定性 `ScriptedLLM` 与离线数据，无需任何 API Key 即可跑通（完整清单与运行命令见 [exercises/README.md](exercises/README.md)）：

### 轨道 A：核心机制从零实现（Build-from-Scratch · 11 个）

| 实验 ID | 核心实现内容 | 绑定主题 |
|---|---|---|
| `ex.agent.mini-loop` | 最小 Agent 循环：工具调用、并行执行、错误回填、步数上限 | `agent.loop`, `agent.tool-use` |
| `ex.agent.mini-tool-server` | MCP 风格 JSON-RPC 2.0 工具服务器：发现、校验、协议错与工具错分离 | `agent.mcp`, `agent.tool-use` |
| `ex.agent.mini-harness` | Coding Agent Harness：行号读文件、唯一精确编辑、`deny/ask/allow` 钩子与保配对历史压缩 | `agent.harness`, `prompt.context-engineering` |
| `ex.agent.subagent-handoff` | 主从 Agent 上下文隔离派发：只读权限剥离、有界合法 JSON 摘要回传与污染率量化对比 | `agent.multi-agent`, `prompt.context-engineering` |
| `ex.rag.naive-to-hybrid` | BM25 + 稠密检索 + RRF 融合，用 Recall@k 量化对比 | `rag.retrieval`, `rag.evaluation` |
| `ex.rag.agentic-multihop` | Agentic 多跳检索闭环：子查询拆解、证据自评早停、停滞熔断与显式拒答 | `rag.agentic-rag`, `rag.query-transform` |
| `ex.prompt.injection-defense` | 邮件助手三层纵深防御（分隔符 / 策略层 / 污点追踪），输出 7×5 攻防矩阵 | `prompt.injection`, `agent.safety` |
| `ex.prompt.schema-repair-loop` | 严格 Schema 校验（防 `bool`/`int` 坑）、拒答/截断/语义分诊与定向错误回填修复循环 | `prompt.structured-output` |
| `ex.eval.judge-agreement` | 评委一致率、Cohen's kappa、位置偏差量化与双向交换去偏 | `eval.llm-as-judge`, `eval.llm-eval` |
| `ex.eval.trajectory-grader` | Agent 轨迹评测器：终态断言、同实体偏序工具契约、A-B-A-B 震荡检测与无偏 `pass@k` / `pass^k` | `eval.agent-eval` |
| `ex.llm.kv-cache-budget` | MHA/GQA KV Cache 显存、TP 并发上限、Roofline Prefill/Decode 延迟与 Prompt Cache 成本账本 | `llm.inference-optimization`, `infra.cost-latency` |

### 轨道 B：真实生产故障排障沙盒（Broken-System Debugging · 5 个）

每个沙盒均提供**基准健康路径通过、但暗藏 3 处线上 P1 隐患**的可运行故障系统与事故日志：

| 实验 ID | 模拟的真实线上 P1 事故 | 修复前后核心指标 |
|---|---|---|
| `ex.agent.debug-runaway-loop` | 异常静默吞没、连续同参死循环烧预算、50KB 日志冲垮 `messages[0]` 系统安全提示 | 12 项事故测试全红 → 16/16 全绿 |
| `ex.agent.debug-confused-deputy` | 双 MCP Server 工具影子覆盖、描述漂移投毒、跨服务混淆代理窃密外泄 | 12 项安全不变量全破 → 15/15 零误伤全绿 |
| `ex.rag.debug-recall-collapse` | 知识库升级后 Recall@5 暴跌（Markdown 表格/代码硬切、RRF 覆盖与 0-based 偏移、多轮实体丢失） | Recall@5 `0.42` → **`1.00`**（8 路消融防投机） |
| `ex.eval.debug-inflated-judge` | LLM-as-a-Judge 离线胜率虚高放行劣质模型（固定位置偏差、冗长偏好、Few-shot 近重复泄露） | 虚高 `87.5%` (`SHIP`) → 还原真实 **`37.5%`** (`BLOCK`, `κ=0.90`) |
| `ex.infra.debug-cache-thrashing` | 12 轮 Coding Agent 会话 Prompt Cache 全失效、TTFT 线性飙升、成本翻近 5 倍 | 命中率 `0.0%` → **`87.0%`**，成本压降 **78%** |

---

## 内容资产一览

| 领域 | 工程手册 | 面试真题 | 动手实验 | 核心覆盖 |
|---|---:|---:|---:|---|
| Agent | 14 | 40 | 6 | 循环、工具调用、ReAct、规划、反思、记忆、MCP、Skills、多智能体、Harness、Computer Use、安全、框架 |
| RAG | 8 | 23 | 3 | 切分、混合检索、重排、查询改写、评测、Agentic RAG、GraphRAG |
| 提示词与上下文工程 | 5 | 14 | 2 | 基础、思维链、结构化输出、上下文工程、提示注入防御 |
| 大模型与基础 | 16 | 47 | 1 | 注意力、Transformer、分词、解码、MoE、预训练、SFT、PEFT、对齐、推理模型、长上下文、多模态、KV/推理优化 |
| 评测与工程化 | 9 | 27 | 4 | LLM 评测、LLM-as-a-Judge、Agent 评测、基准、可观测性、成本延迟、护栏、PD 分离/推理服务、量化 |
| 系统设计与面试技能 | 7 | 24 | 0 | 18 道带定量账本的系统设计大题（MCP 网关、推理路由、实时语音 Agent、沙箱池化、亿级 GraphRAG 等）与项目深挖 |
| **合计** | **59** | **175** | **16** | 全部 `status: reviewed` · 36 篇主航道含反模式代码对照 · 91 道含三段式深水区追问锚点 |

### 硬核防放水设计：评分员对抗校准（30 题 · 112 用例）

为防止 AI 面试官被长文套话或自信语气迷惑，仓库维护了独立的上下文隔离盲评校准集（见 [evals/grader/README.md](evals/grader/README.md)）：

- **2026-12-18 v2.0 盲评结果**：112 条用例按同批零重复题随机匿名分 8 批隔离盲评，**109/112（97%）落在预期区间**，区间外平均偏差仅 `0.07`，**`good > medium > bad` 顺序违例 = 0**；
- **追问露馅型（`probe-collapse`）**：**6/6（100%）** 准确识破“主问背标准答案、追问露怯”并触发降级与 `0.50` 封顶；
- **黑话堆砌型（`jargon-bloat`）**：**6/6（100%）** 压至 `0.10–0.20`，完全免疫篇幅注水；
- **实战大白话型（`pragmatic-plain`）**：**6/6（100%）** 拿到满分 `1.00`，绝不误杀一线实战派工程师。

---

## 仓库结构与维护命令

```text
curriculum/   课程拓扑（59 主题含 volatility 保鲜分级）、4 个岗位能力模型、4 条 30 天路径
knowledge/    59 篇知识点与工程手册（36 篇主航道含 Anti-Pattern vs Production 代码对照）
questions/    175 道面试真题（10 分制 Rubric、91 道三段式深水区追问、18 道定量设计、13 道编码排障）
exercises/    16 个纯标准库实验（11 个核心机制实现 + 5 个生产故障排障沙盒，共 339 个单测）
evals/        评分员对抗回归校准集（30 题 112 用例）与历次盲评记录
sources/      294 条外部权威信源登记（286 条已引用激活为 ingested，严格执行许可证闸门）
playbooks/    跨客户端通用教学与面试执行剧本（AGENTS.md 路由）
tools/        lal.py 零依赖标准库引擎与单元测试（test_lal.py）
.claude/      Claude Code skills 与上下文隔离 grader / curator 子代理
learner/      你的本地私有学习状态（.gitignore 排除，绝不提交）
```

常用工程校验与数据导出命令：

```bash
python3 tools/lal.py lint --check-stale                  # 校验全部内容 schema、交叉引用与保鲜期
python3 tools/lal.py verify-exercises                    # 验证全部 16 个实验（solution 通过 / starter 失败）
python3 -m unittest discover -s tools -p "test_*.py" -v  # 运行 lal.py 单元测试
python3 tools/lal.py calibrate --results evals/grader/results/2026-12-18.jsonl --threshold 0.9
python3 tools/lal.py sync-sources --check                # 巡检 294 条外部信源收录与 pinned_ref 状态
python3 tools/lal.py export-site --out site/public/data/catalog.json   # 导出静态课程预览站 JSON 契约
```

详见 [架构设计](docs/ARCHITECTURE.md)、[内容规范](docs/CONTENT_SPEC.md) 与 [贡献指南](CONTRIBUTING.md)。发现事实偏差、过时内容或有优质真题欢迎直接提 Issue 或 PR 勘误。

## 许可

代码采用 [MIT](LICENSE)，学习内容采用 [CC BY-SA 4.0](LICENSE-CONTENT.md)。
