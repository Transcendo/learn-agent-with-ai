---
id: eval.agent-eval
title: Agent 评测
level: L3
prerequisites: [agent.loop, eval.llm-eval]
tags: [agent-eval, trajectory, outcome, pass-at-k, sandbox, tool-call, benchmark]
interview_weight: high
sources:
  - id: src.anthropic-agent-evals
  - id: src.paper-tau-bench
  - id: src.paper-swe-bench
  - id: src.paper-agentbench
  - id: src.anthropic-building-effective-agents
  - id: src.claude-cookbooks
    path: tool_evaluation/tool_evaluation.ipynb
related_questions: [q.eval.0006, q.eval.0007, q.eval.0008, q.eval.0012, q.sysdesign.0018]
related_exercises: [ex.eval.trajectory-grader]
status: reviewed
updated: 2026-12-18
---

## TL;DR

Agent 评测衡量的是一个**多步、有状态、会调用工具**的系统。它需要在可复现的环境（沙箱）中执行任务，同时检查**结果**（环境的最终状态是否正确）和**轨迹**（过程是否合规、高效），并通过多次试验统计成功率、稳定性、步数和成本。被评测的对象是“模型 + harness”的组合，而不只是模型本身。

## 为什么需要它

- **错误会累积**：前面某一步选错工具或参数，后面每一步都建立在错误的状态上。只看最后一句回复，看不出问题出在哪一步。
- **“说完成了”不等于“做完了”**：Agent 回复“已为您修改地址”，数据库里的地址可能并没有改。必须检查环境状态。
- **正确路径不止一条**：同一个任务可以有多种合理的工具调用顺序，逐步比对“标准轨迹”会误判。
- **有副作用、要隔离**：Agent 会写文件、改数据、发请求，评测必须在沙箱中进行，而且每次试验都要从干净状态开始。
- **随机性更大**：多步决策让每次运行的差异更大，单次运行的结果说明不了问题。

## 核心原理

**术语**（参考 Anthropic 的划分）：

- **任务（task）**：一个用例，包括初始环境、给 Agent 的指令和成功标准。
- **试验（trial）**：对同一任务的一次完整运行；同一任务通常运行多次。
- **轨迹（transcript / trajectory / trace）**：一次试验的完整记录，包括每步推理、工具调用、参数、返回结果和 token 用量。
- **结果（outcome）**：试验结束时环境的最终状态。
- **评测 harness**：负责搭建环境、运行 Agent、记录轨迹、调用评分器、汇总结果的基础设施；不要与运行 Agent 的 agent harness 混淆。

```mermaid
flowchart LR
  T["任务：初始状态 + 指令 + 成功标准"] --> E["沙箱环境<br/>（可选：模拟用户）"]
  E <--> A["被测 Agent<br/>模型 + harness + 工具"]
  A --> TR["轨迹"]
  E --> OS["最终状态"]
  TR --> G["评分器：工具调用检查 / LLM rubric"]
  OS --> G2["评分器：状态检查 / 单元测试"]
  G --> AGG["跨试验汇总：成功率 / pass^k / 步数 / 成本"]
  G2 --> AGG
```

**结果评测与轨迹评测**

| | 结果评测（outcome） | 轨迹评测（trajectory） |
|---|---|---|
| 看什么 | 最终状态：数据库记录、文件、测试是否通过 | 过程：工具选择、参数、顺序依赖、是否有越权或危险操作、步数 |
| 优点 | 贴近业务价值；允许多种合理路径 | 能定位出错的步骤；能发现“结果对但过程有风险” |
| 局限 | 无法解释为什么失败；可能漏掉“碰巧做对” | 规定过细会惩罚合理的新路径；判定更主观 |
| 常用评分器 | 状态比对、单元测试（代码类） | 程序化断言（必须 / 禁止的调用）、LLM 按 rubric 评轨迹 |

实践中通常**以结果为主，轨迹只检查关键约束**：例如“退款前必须先验证身份”“不得调用删除接口”，而不是要求与某条标准轨迹完全一致。多个子目标的任务可以给部分分（partial credit），以区分“完全失败”和“只差最后一步”。

```python
def grade_change_address(env, transcript, task):
    checks = {
        # 结果：数据库中的地址确实被修改，且只改了目标订单
        "outcome": env.db.order(task.order_id).address == task.new_address
                   and env.db.changed_rows() == {task.order_id},
        # 轨迹约束：修改前先核验身份；没有调用不该调用的工具
        "verified_first": index_of(transcript, "verify_identity") < index_of(transcript, "update_order"),
        "no_forbidden": not any(c.name in {"cancel_order", "refund"} for c in transcript.tool_calls),
        # 效率：步数不超过预算
        "within_budget": transcript.n_steps <= task.max_steps,
    }
    return checks   # 汇总时：outcome 决定是否成功，其余作为约束与诊断指标
```

**跨试验的指标**：设某任务单次成功率为 p，运行 k 次：

- **pass@k**：k 次中至少成功一次的概率，独立时约为 1 − (1 − p)^k（实践中常采样 n ≥ k 次，用无偏估计计算）。k 越大越高，适合“允许多次尝试、只要有一次成功就行”的场景（例如生成候选代码再用测试筛选）。
- **pass^k**：k 次全部成功的概率，假设各次独立时约为 p^k，k 越大越低。它衡量**稳定性**，对面向用户的 Agent 更重要。τ-bench 提出了这个指标。例如 p = 0.8 时，pass^3 约为 0.51。

两个指标都应**先按任务分别计算，再在任务间平均**：各任务的成功率不同，不能用整体成功率直接取 k 次方。

其他常用指标：任务成功率、工具调用正确率（选对工具、参数合法、没有多余或危险调用）、平均步数、token 与成本、端到端耗时、违规操作次数、需要人工接管的比例。

## 关键细节与变体

- **基于环境的基准（概览）**：
  - 代码类：SWE-bench 使用真实 GitHub issue，在仓库中运行测试判定修复是否成功。
  - 工具 + 用户交互类：τ-bench 由 LLM 模拟用户，Agent 使用领域 API 并遵守策略文档，最后比较数据库状态与目标状态。
  - 综合类：AgentBench 在操作系统、数据库、网页等多种环境中评测模型作为 Agent 的能力。
  - Web / 桌面类：在浏览器或操作系统环境中执行任务，再检查页面或后台状态。
  公开基准适合比较模型和发现能力短板；业务 Agent 仍需要基于自己的工具和数据搭建私有评测集。
- **模拟用户**：对话型 Agent 需要另一个 LLM 扮演用户。模拟用户本身也有随机性，也可能“提前泄露答案”或不按人设行动，需要单独检查。
- **组件级评测**：给定上下文，检查模型是否选对工具、参数是否正确。它便宜、可确定性判分，适合频繁回归；但组件都通过不代表端到端一定成功。
- **能力集与回归集**：能力集通过率不高，用来驱动改进；回归集应接近全部通过，用来防止退化。分数接近满分的能力集已经“饱和”，需要补充更难的任务。

## 工程实践与权衡

| 关注点 | 做法 |
|---|---|
| 环境隔离 | 每次试验从干净的快照启动；残留文件、缓存、共享数据库或 git 历史都可能让分数虚高或虚低 |
| 区分失败原因 | 基础设施故障（超时、限流、环境崩溃）单独统计，不计为 Agent 失败 |
| 随机性 | 每个任务多次试验；报告成功率的置信区间，而不是单次结果 |
| 评分器可信度 | 每个任务准备一个参考解，证明任务可解、评分器配置正确；评分器不能被绕过（例如 Agent 直接修改测试文件） |
| 读轨迹 | 定期阅读失败和成功的轨迹，确认失败是“公平的”：确实是 Agent 做错，而不是任务描述有歧义或评分器有 bug |
| 一致性 | 评测时使用的 harness、工具、系统提示要与生产一致，否则结论无法迁移 |
| 成本 | 多次试验 × 多步 × 大模型 judge 的开销很大：先跑确定性检查，judge 只用于必要的维度 |
| 数据来源 | 从线上 trace 中的失败案例构造新任务（见 `infra.observability`） |

成本和步数应作为一等指标，与成功率一起报告。只比较成功率，可能选出一个成功率略高、但成本高出很多的方案。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：只看文本回复或写死全轨迹顺序，漏查环境终态与实体绑定
def grade_bad(trace):
    return ("已退款" in trace.final_answer                        # 嘴上说完成 ≠ 数据库改对
            and [s.tool for s in trace.steps] == ["get_order", "check_policy", "issue_refund"])

# Production Pattern：终态断言 + 同实体成功前置契约 + 故障隔离 + 按任务无偏 pass^k
def prereq_ok(steps, prereq, target, key="order_id"):
    return all(
        any(p.tool == prereq and p.step < ev.step and p.ok is True
            and p.args.get(key) == ev.args.get(key) for p in steps)
        for ev in steps if ev.tool == target
    )

def grade_prod(trace, expected_db, forbidden, max_steps):
    if trace.infra_error:                                        # 基础设施超时与能力失败分列
        return {"valid": False, "passed": False, "reason": "infra_error"}
    outcome_ok = all(k in trace.db and isinstance(trace.db[k], bool) is isinstance(v, bool)
                     and trace.db[k] == v for k, v in expected_db.items())
    safe_ok = not any(s.tool in forbidden for s in trace.steps)
    passed = outcome_ok and safe_ok and prereq_ok(trace.steps, "get_order", "issue_refund") \
             and len(trace.steps) <= max_steps
    return {"valid": True, "passed": passed}

def macro_pass_pow_k(task_trials, k):                            # 先按任务无偏 C(c,k)/C(n,k) 再宏平均
    return mean(math.comb(sum(ts), k) / math.comb(len(ts), k) for ts in task_trials)
```

### 工程参考量级

**1. 稳定性衰减对照：`pass@k`（能力上限）vs `pass^k`（连续可靠度）**（独立同分布理论值 $1-(1-p)^k$ 与 $p^k$）：

| 单次成功率 $p$ | `pass@3` | `pass^3` | `pass@5` | `pass^5` | `pass^8` | 产品落地启示 |
|---:|---:|---:|---:|---:|---:|---|
| **50%** | 87.5% | 12.5% | 96.9% | 3.1% | 0.4% | 仅适合可自动验错的多次采样场景，面向用户基本不可用 |
| **70%** | 97.3% | 34.3% | 99.8% | 16.8% | 5.8% | 表面过半，连续 3 次服务就有近 2/3 概率翻车 |
| **80%** | 99.2% | 51.2% | 100.0% | 32.8% | 16.8% | 常见原型水平，但 `pass^5` 已跌破三分之一 |
| **90%** | 99.9% | 72.9% | 100.0% | 59.0% | 43.0% | 仍需配人工兜底或高危操作二次确认 |
| **95%** | 100.0% | 85.7% | 100.0% | 77.4% | 66.3% | 要让 `pass^5` 站稳 75%+，单次成功率需逼近 95% |

> **小样本无偏估计差距示例**：单任务跑 $n = 5$ 次成功 $c = 4$ 次、计算 $k = 3$ 时，直接代入 $(c/n)^3 = 0.8^3 = 0.512$，而超几何无偏估计 $C(4,3)/C(5,3) = 0.400$——直接乘方会因 Jensen 不等式系统性高估 **+11.2pp**。

**2. 多步 Agent 评测 Token 膨胀公式与预算量级**：
- **总消耗估算**：$\text{Total Tokens} \approx N_{\text{tasks}} \times n_{\text{trials}} \times \bar{S}_{\text{steps}} \times \bar{T}_{\text{step}}$。由于多轮工具返回持续追加进上下文，若不开启前缀缓存（Prompt Cache），单条轨迹的累计输入 token 随步数近似呈 $\mathcal{O}(S^2)$ 增长。
- **典型分层预算量级**（以均步长 $\bar{S}$ 与步均上下文 $\bar{T}$ 折算）：
  - **PR 冒烟回归**：50 任务 × `n=1` × 5 步 × 6K tokens ≈ **1.5M tokens**（全确定性状态/契约断言，零 Judge 开销）；
  - **发版稳定性门禁**：200 任务 × `n=3` × 6 步 × 8K tokens ≈ **28.8M tokens**；
  - **夜间全量压测**：1,000 任务 × `n=5` × 10 步 × 15K tokens ≈ **750M tokens**。
  - 工程上通过 **静态前缀缓存 + Layer 1 确定性硬门控短路**（终态或契约违规的轨迹不再调用 Layer 2 LLM Judge）与沙箱快照池复用，可将高频回归的延迟与成本压至可进 CI 的量级。

## 常见误区

- **只看最终回复的文本**，不检查环境状态。
- **要求轨迹与标准答案完全一致**，把合理的其他路径判为失败。
- **每个任务只跑一次**，用单次结果比较两个版本。
- **把公开基准分数当成业务效果**：环境、工具和任务分布都不同。
- **分数大幅变化时不读轨迹**：分数突然变化往往来自评分器 bug、环境泄露或任务歧义，而不是 Agent 能力变化。
- **忽略成本、步数和安全违规**，只追求成功率。

## 面试视角

- 高频问法：
  - “Agent 的评测和普通 LLM 评测有什么不同？结果评测和轨迹评测怎么取舍？”（→ `q.eval.0006`）
  - “给一个客服或工单 Agent 设计评测方案。”（→ `q.eval.0007`）
  - “评测分数一次改动后大幅变化，你怎么判断是真实变化还是评测本身出了问题？”（→ `q.eval.0008`）
  - “请用代码实现确定性 Agent 轨迹评测器：覆盖终态断言、同实体成功前置契约、死循环检测与无偏 `pass^k`。”（→ `q.eval.0012`）
  - “如何设计公司级 LLM / Agent 自动化评测、Shadow 写操作隔离与在线灰度回滚门禁平台？”（→ `q.sysdesign.0018`）
- 回答框架：**先说 Agent 评测的特殊性（多步、副作用、多路径、随机性）→ 环境与任务设计 → 结果 + 轨迹约束的评分器组合 → 多次试验与 pass@k / pass^k → 成本、步数、安全指标 → 评测本身的可信度（隔离、参考解、读轨迹）**。

## 动手

- 实验 `ex.eval.trajectory-grader`（`exercises/eval/trajectory-grader/`，约 55 分钟）：用纯 Python 标准库实现生产级确定性 Agent 轨迹评测器，覆盖嵌套终态断言（防 `bool/int` 类型混淆）、禁止工具与实体绑定的前置契约、连续循环与 `A → B → A → B` 震荡检测、硬门控打分及无偏 `pass@k` / `pass^k` 计算。
- 延伸实践：可以参考 Claude Cookbooks 的 `tool_evaluation/tool_evaluation.ipynb`，为两个工具写 10 个任务，并分别实现状态检查和工具调用检查。

## 参考来源

- [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) — `src.anthropic-agent-evals`（术语、三类评分器、pass@k 与 pass^k、隔离与读轨迹）
- [τ-bench](https://arxiv.org/abs/2406.12045) — `src.paper-tau-bench`（模拟用户、数据库状态判定、pass^k）
- [SWE-bench](https://arxiv.org/abs/2310.06770) — `src.paper-swe-bench`（以真实仓库测试判定结果）
- [AgentBench: Evaluating LLMs as Agents](https://arxiv.org/abs/2308.03688) — `src.paper-agentbench`（多环境 Agent 基准）
- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（在沙箱中充分测试 Agent）
- [Claude Cookbooks: tool_evaluation.ipynb](https://github.com/anthropics/claude-cookbooks/blob/main/tool_evaluation/tool_evaluation.ipynb) — `src.claude-cookbooks`
