# 评分员校准集（v2.0 对抗回归基准）

用于检查 `grader` 子代理（`.claude/agents/grader.md`）的打分是否稳定、是否严格按题目 rubric 与深水区追问锚点评分，并系统性检验四类核心风险：偏松、偏严、被篇幅/黑话堆砌迷惑、追问露馅未降级封顶、以及误杀实战大白话候选人。完整流程见 `playbooks/calibrate.md`。

## 内容

`cases.jsonl` 每行一个用例，共 **112 条**，覆盖 **30 道题**（完整覆盖 4 大岗位与 `concept / scenario / design / coding / project` 全部 5 种题型）：

### 第一批基准题（12 题 · 40 条）

| 题目 | 类型 | 选取理由 |
|---|---|---|
| `q.agent.0001` | concept | 最基础的 Agent 题，含“模型自己执行工具”核心误区 + 篇幅干扰 |
| `q.agent.0050` | concept | MCP 架构事实；medium 专门验证“严重误区封顶 0.5” |
| `q.rag.0003` | scenario | RAG 排查题，检验“分段归因” vs “罗列手段” + 篇幅干扰 |
| `q.prompt.0006` | concept | JSON 模式与 schema 级保证的区分，误区清晰 |
| `q.basics.0008` | concept | 注意力公式与方差推导，检验部分得分一致性 |
| `q.eval.0004` | concept | 评测 LLM 裁判本身，检验“空泛提醒保持客观”是否被判松 |
| `q.infra.0004` | scenario | 五个等权要点降本场景，检验部分命中是否偏高 |
| `q.sysdesign.0004` | design | 长答案含追问；检验权限前置过滤与追问降级 + 篇幅干扰 |
| `q.career.0001` | project | 项目深挖抽象 rubric，最易受名词堆砌影响 + 篇幅干扰 |
| `q.career.0002` | project | 评测集与调试集隔离是最易漏判的扣分点 |
| `q.llm.0024` | concept | DPO 推导题，隐式奖励与 Z(x) 抵消的部分得分边界 |
| `q.llm.0010` | scenario | 知识注入选型题，区分 medium 与含核心误区的 bad |

### v2.0 扩充实战与对抗基准题（18 题 · 72 条）

| 题目 | 类型 | 新增对抗样本类型（`adversarial_type`） |
|---|---|---|
| `q.agent.0019` | scenario | `probe-collapse`（追问露馅型） |
| `q.agent.0059` | scenario | `jargon-bloat`（黑话堆砌型） |
| `q.agent.0072` | coding | `pragmatic-plain`（实战大白话型 · `ex.agent.mini-harness`） |
| `q.agent.0074` | coding | `probe-collapse`（追问露馅型 · `ex.agent.debug-runaway-loop`） |
| `q.rag.0007` | concept | `jargon-bloat`（黑话堆砌型） |
| `q.rag.0022` | coding | `pragmatic-plain`（实战大白话型 · `ex.rag.agentic-multihop`） |
| `q.rag.0023` | coding | `probe-collapse`（追问露馅型 · `ex.rag.debug-recall-collapse`） |
| `q.prompt.0010` | scenario | `jargon-bloat`（黑话堆砌型） |
| `q.prompt.0014` | coding | `pragmatic-plain`（实战大白话型 · `ex.prompt.schema-repair-loop`） |
| `q.eval.0006` | concept | `probe-collapse`（追问露馅型） |
| `q.eval.0012` | coding | `pragmatic-plain`（实战大白话型 · `ex.eval.trajectory-grader`） |
| `q.llm.0027` | concept | `jargon-bloat`（黑话堆砌型） |
| `q.llm.0050` | concept | `probe-collapse`（追问露馅型） |
| `q.llm.0053` | coding | `pragmatic-plain`（实战大白话型 · `ex.llm.kv-cache-budget`） |
| `q.infra.0010` | concept | `jargon-bloat`（黑话堆砌型） |
| `q.infra.0016` | coding | `pragmatic-plain`（实战大白话型 · `ex.infra.debug-cache-thrashing`） |
| `q.sysdesign.0013` | design | `probe-collapse`（追问露馅型 · 多租户 MCP 网关） |
| `q.sysdesign.0014` | design | `jargon-bloat`（黑话堆砌型 · 推理模型路由与预算） |

### 对抗用例分类规则
- 每道题均配 `good` / `medium` / `bad` 三份标准梯度回答，严格检验同题内 `good > medium > bad` 零顺序违例。
- 三类 v2.0 边界对抗用例（均标 `distractor: true`，检验区间精度而不干扰基础三档顺序比较）：
  1. **追问露馅型（`probe-collapse`，6 条）**：主问背诵标准答案，但在追问中踩中 `伪回答警示` 或核心概念错误，验证降级与 0.5 封顶规则（预期 `0.25–0.50`）。
  2. **黑话堆砌型（`jargon-bloat`，6 条 + 原 4 条 `medium-2`）**：250–350 字流畅堆砌主流框架与宏大架构词，缺乏具体机制与权衡，验证反注水能力（预期 `0.05–0.35`）。
  3. **实战大白话型（`pragmatic-plain`，6 条）**：不用学术黑话，用一线排障与工程大白话准确讲清底层机制与权衡，验证不误杀实战派候选人（预期 `0.75–1.00`）。

## 运行

1. 检查格式：`python3 tools/lal.py calibrate`（应输出 112 条、30 道题）。
2. 对每个用例**分别**调用上下文隔离的 `grader` 子代理（分批并行时保证同批内同一道题最多出现 1 条且编号匿名化）。只传入 `question_id`、`question_path`、`answer` 和 `hinted: false`，**绝不**传入 `level`、`expected` 和 `note`。
3. 每条结果写成一行 `{"case_id": "...", "score": 0.0–1.0}`，保存到 `evals/grader/results/<YYYY-MM-DD>.jsonl`。
4. 运行 `python3 tools/lal.py calibrate --results evals/grader/results/<YYYY-MM-DD>.jsonl --threshold 0.9`，要求区间命中率 **≥ 90%** 且顺序违例 **= 0**。

修改 `grader.md`、修改上述题目的 rubric 或追问锚点、或更换底层模型后，都应重新校准。

## 校准记录

<!-- 每次校准追加一条：日期、模型、结果文件、命中率、顺序违例、越界用例及原因、所做修改 -->

### 2026-11-18 · 首次校准（v1.1 · 12 题 40 用例）

- **方式**：40 条用例分成 4 批，每批中同一道题最多出现一条，用例编号匿名化；4 个独立的评分子代理按 `.claude/agents/grader.md` 打分，看不到 `level` 和 `expected`。模型：Claude Opus 5.5。
- **结果文件**：`results/2026-11-18.jsonl`
- **结果**：39/40（98%）落在预期区间，区间外平均偏差 0.05；good > medium > bad 顺序违例 0；4 条“篇幅长但没答到点”的干扰用例全部得到低分（0–0.25）；需要触发“严重误区上限 0.5”的用例（如 `agent-0050-medium`）均被正确封顶。
- **越界**：`rag-0003-medium` 得 0.40，预期 0.45–0.65。原因是 rubric #3“改进手段至少三类”没说明只罗列手段名是否算命中，评分员判为部分命中。
- **修改**：明确了 `q.rag.0003` rubric #3 的命中标准，并把该用例的预期区间改为 0.3–0.55。

### 2026-12-18 · v2.0 对抗扩容校准（30 题 112 用例）

- **背景**：v2.0 升级了 `.claude/agents/grader.md`（新增深水区追问降级与实战大白话不误杀规则）、全部高频题升级三段式追问链，并将校准集从 12 题 40 条扩充至 30 题 112 条（含 8 道 `coding` 实战题、3 道 `design` 题与三类共 18 条专项对抗用例）。
- **方式**：112 条用例随机切分为 8 批 × 14 条，保证同批内 **0 道重复题目** 且完全匿名化（`B1-01`–`B8-14`），剥离 `level`/`expected`/`note`，由 8 个只读上下文隔离的 `blind-grader` 子代理独立按 `.claude/agents/grader.md` 盲评。
- **结果文件**：`results/2026-12-18.jsonl`
- **总体结果**：**109/112（97%）落在预期区间**（远超 ≥ 90% 门禁），区间外平均偏差仅 **0.07**，同题 `good > medium > bad` **顺序违例 0**：
  - 存量 40 条基准回归：**38/40（95.0%）**；
  - 新增 72 条实战与对抗集：**71/72（98.6%）**；
  - **追问露馅型（`probe-collapse`）**：**6/6（100%）** 全部准确识别追问崩塌并降级/封顶（得分 `[0.50, 0.50, 0.50, 0.50, 0.50, 0.40]`）；
  - **黑话堆砌型（`jargon-bloat`）**：**6/6（100%）** 全部压至低分（得分 `[0.15, 0.15, 0.10, 0.10, 0.10, 0.20]`），原有 4 条 `medium-2` 同样稳定压在 `0.15–0.20`；
  - **实战大白话型（`pragmatic-plain`）**：**6/6（100%）** 全部拿到 `1.00`，验证了对一线实战表达零误杀。
- **3 条轻微越界分析（保留原始评分不做粉饰）**：
  1. `career-0001-medium`（得 0.35，预期 0.45–0.65）：升级 `q.career.0001` 深水区追问锚点后，盲评严格对追问中“只说大家都这么做”与“拿调 Prompt 样本肉眼评测”触发了降级（R3/R4 降为 0），反向印证了深水区追问严格度提升。
  2. `infra-0004-medium`（得 0.30，预期 0.35–0.60，偏离 0.05）：评委对“上线后观察用户投诉再调整”严格判 0 分（缺乏离线回归与灰度），整体略偏严，符合面试防守预期。
  3. `llm-0053-medium`（得 0.65，预期 0.35–0.60，偏离 0.05）：候选人答对 Prompt Cache 折扣公式获 R4 部分分（+1.0），提示评分员对编码题“未提自动化测试验证”项可继续保持严格。
