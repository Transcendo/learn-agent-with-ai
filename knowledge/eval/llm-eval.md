---
id: eval.llm-eval
title: LLM 评测方法
level: L2
prerequisites: [prompt.basics]
tags: [evaluation, eval-set, offline-eval, online-eval, regression-test, human-eval, metrics]
interview_weight: high
sources:
  - id: src.aie-book
    path: chapter-summaries.md
    anchor: Chapter 3. Evaluation Methodology / Chapter 4. Evaluate AI Systems
  - id: src.hamel-evals
  - id: src.claude-docs-eval
  - id: src.anthropic-agent-evals
  - id: src.claude-cookbooks
    path: misc/building_evals.ipynb
  - id: src.openai-cookbook
    path: examples/evaluation/Getting_Started_with_OpenAI_Evals.ipynb
related_questions: [q.eval.0001, q.eval.0002, q.eval.0003, q.eval.0013]
related_exercises: [ex.eval.judge-agreement, ex.eval.debug-inflated-judge]
status: reviewed
updated: 2026-12-18
---

## TL;DR

LLM 评测（evaluation，常简称 eval）是用**可重复的数据集 + 评分方法**，衡量一个 LLM 应用在**你自己的任务**上的质量、安全性、成本和延迟，用来回答“这次改动是变好还是变坏”。它包括上线前的**离线评测**和上线后的**在线评测**，并作为回归测试接入 CI，形成“线上问题 → 评测集 → 改进 → 再验证”的闭环。

## 为什么需要它

- **输出开放且不确定**：同一输入多次运行结果可能不同，“正确答案”往往不止一个，无法像传统软件那样只写几个 `assertEqual`。
- **改一处坏一处**：改提示词、换模型、调检索参数，常常修好一类问题的同时弄坏另一类。没有评测集，只能靠“感觉”（vibe check），而且无法区分真实回归和随机噪声。
- **公开榜单不等于你的业务**：通用基准衡量的是通用能力，而且可能已经进入模型的训练数据（数据污染，contamination）。它们适合初筛模型，不能代替针对自己任务的评测。
- **模型迭代很快**：有评测集的团队可以在几天内判断新模型是否值得切换，没有的团队只能重新人工试一遍。

## 核心原理

一次评测由四部分组成：

1. **评测集（eval set）**：一组用例，每条包含输入、可选的参考答案或判定标准，以及切片标签（意图、难度、语言、是否对抗样本等）。
2. **被测系统（SUT）**：提示词 + 模型 + 参数 + 检索 / 工具配置。每个要素都要记录版本。
3. **评分器（grader）**：把一条输出变成分数或通过 / 不通过。
4. **聚合与对比**：按整体和切片汇总，并与基线版本对比。

评分方法从“最客观”到“最灵活”可以排成一条谱系：

| 类别 | 例子 | 优点 | 局限 |
|---|---|---|---|
| 确定性检查 | 精确匹配、正则、JSON Schema 校验、执行代码跑单元测试（functional correctness） | 快、便宜、可复现 | 只适用于有明确对错的部分 |
| 基于参考的相似度（reference-based） | BLEU / ROUGE 等 n-gram 重叠、Embedding 相似度 | 自动化、便宜 | 需要参考答案；对措辞敏感，开放式任务上与人类判断相关性有限 |
| 无参考评估（reference-free） | 按 rubric 由 LLM 打分（见 `eval.llm-as-judge`）、与给定上下文的事实一致性、安全分类器 | 可以评开放式输出，不需要标准答案 | 需要与人工标注校准，有偏差和成本 |
| 人工评测（human eval） | 领域专家打分、成对偏好、抽样审核 | 质量的“金标准” | 慢、贵、标注者之间会有分歧 |

实际系统通常**组合使用**：能用确定性检查的部分尽量不交给模型判断，剩下的主观维度用 LLM judge，人工评测用来校准 judge 和抽检。

```python
def run_eval(dataset, system, graders, baseline_scores):
    rows = []
    for case in dataset:                                  # 每条用例
        outs = [system(case.input) for _ in range(N_TRIALS)]  # 非确定性 → 多次采样
        for g in graders:                                 # 规则 / 相似度 / LLM judge
            rows.append({"case": case.id, "slice": case.tags, "grader": g.name,
                         "score": mean(g(case, o) for o in outs)})
    report = aggregate(rows, by=["grader", "slice"])      # 看整体，也看切片
    regressions = compare(report, baseline_scores)        # 与基线配对比较
    return report, regressions                            # CI 根据 regressions 决定是否放行
```

## 关键细节与变体

**离线评测与在线评测**

| | 离线（offline） | 在线（online） |
|---|---|---|
| 时机 | 上线前，开发和 CI 中 | 上线后，基于真实流量 |
| 数据 | 固定评测集 | 真实请求与用户行为 |
| 信号 | 规则 / 参考答案 / LLM judge / 人工标注 | 显式反馈（点赞、点踩）、隐式信号（重新生成、复制、放弃、转人工）、A/B 实验、对线上抽样做 judge 打分 |
| 优势 | 可复现、可控、能挡住回归 | 反映真实分布和真实价值 |
| 局限 | 评测集可能与真实分布偏离 | 噪声大、反馈稀疏且有偏、出问题时用户已经受影响 |

**构建评测集**

- **来源**：真实日志采样（脱敏后）、bug 单和用户投诉、专家手写的关键场景、模型合成后经人工审核的数据。
- **覆盖**：按意图、难度、长尾、语言、对抗或安全样本分切片。**正反两面都要测**：只测“越界请求应该拒答”而不测“正常请求不应拒答”，会把系统优化成过度拒答。
- **规模**：可以从几十条真实失败案例开始，随问题暴露持续追加。不需要等到几千条才开始。
- **标签质量**：写标注指南；关键用例由两人独立标注，用一致性指标（如 Cohen's kappa）发现标准不清的地方。两个专家判不出一致结论的用例，应先改清楚题目。
- **防过拟合**：评测集也会被“刷”。保留一部分不参与日常调参的留出集（held-out），并定期补充新样本。

**能力评测与回归评测**：能力评测衡量“还有哪些做不好”，通过率不高才有提升空间；回归评测衡量“原来能做的是否还能做”，应接近全部通过。能力评测中已经稳定通过的用例，可以逐步转入回归集。

**统计意识**：输出有随机性，小样本上几个百分点的差异可能只是噪声。可以对同一批用例做新旧版本的配对比较，多次采样，用 bootstrap 等方法估计置信区间；只看平均分会掩盖某个切片的明显退化。

**人工评测设计**：二元判断或少档量表比 1–10 分更一致；成对比较（A 和 B 哪个更好）比绝对打分更容易判断；评审时隐藏版本信息（盲评）。

## 工程实践与权衡

- **CI 中的回归测试分层**：每个 PR 跑一遍快速、确定性的检查（格式、关键断言、少量冒烟用例）；合并前或每晚运行包含 LLM judge 的完整评测。门禁应以“相对基线不退化”为准，而不是固定的绝对分数。
- **固定评测环境**：judge 模型和 judge 提示词也要锁定版本。更换 judge 等于换了一把尺子，前后分数不能直接比较。
- **成本控制**：缓存同一版本对同一输入的输出；先跑便宜的检查，失败的用例不必再调用 judge。
- **把指标拆开**：质量之外，同时跟踪格式合法率、拒答率、延迟、token 和成本。很多“优化”只是用成本换质量。
- **数据飞轮**：线上 trace 中的失败案例 → 人工确认和标注 → 加入评测集 → 修复 → 回归验证（见 `infra.observability`）。

```mermaid
flowchart LR
  P["线上流量 / 反馈"] --> T["失败案例筛选与标注"]
  T --> D["评测集（版本化）"]
  D --> O["离线评测 + CI 门禁"]
  O --> R["灰度 / A/B"]
  R --> P
```

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# Anti-Pattern：单次采样、只看全局均值、无效输出仍调昂贵 Judge、无切片门禁
def gate_bad(cases, new_sys, base_scores, judge):
    scores = [judge(c, new_sys(c.input)) for c in cases]     # 单次运行 + 无确定性短路
    return mean(scores) >= mean(base_scores.values())        # 均分持平会掩盖高危切片崩塌

# Production Pattern：确定性短路 + 多次采样 + 切片退化拦截 + 配对 Bootstrap 置信区间
def eval_case(case, sys, hard_check, judge, k=3):
    scores = []
    for _ in range(k):
        out = sys(case.input)
        scores.append(0.0 if not hard_check(case, out) else judge(case, out))  # 先确定性短路
    return mean(scores)

def gate_prod(cases, new_sys, base_scores, hard_check, judge, slice_drop_tol=0.02):
    deltas, by_slice = [], defaultdict(list)
    for c in cases:
        d = eval_case(c, new_sys, hard_check, judge) - base_scores[c.id]       # 同题配对差值
        deltas.append(d)
        by_slice[c.slice].append(d)
    if any(mean(ds) < -slice_drop_tol for ds in by_slice.values()):
        return False, "slice_regression"                                       # 任一切片退化一票否决
    ci_lo, _ = paired_bootstrap_ci(deltas, n_resamples=1000, alpha=0.05)
    return (ci_lo >= -0.01), f"delta={mean(deltas):+.3f}, 95%CI_lo={ci_lo:+.3f}"
```

### 工程参考量级

以下为典型生产 CI 评测漏斗的数量级参考（实际成本随上下文长度、模型单价与并发度线性缩放）：

| 评测层级 | 触发时机 | 典型规模 × 采样次数 | 评分器策略 | 典型耗时 | 单次成本量级 | 门禁目标 |
|---|---|---|---|---|---|---|
| **L1 PR 冒烟** | 每次 PR 提交 | 50–100 条 × `k=1` | 确定性断言为主（Schema / 正则 / 单测），必要时配极轻量 Judge | 1–3 分钟（高并发） | ~$0.1–$2 | 挡住格式破坏与核心链路回归 |
| **L2 发版回归** | 合并主干 / 发布前 | 300–500 条分切片 × `k=1~3` | 确定性短路 + 版本锁定 LLM Judge（按维度拆分） | 10–25 分钟 | ~$10–$40 | 切片零显著退化 + 配对显著性放行 |
| **L3 深度体检** | 每晚 / 每周定时 | 1,000+ 条（含留出集与对抗集）× `k=3~5` | 全量评分器 + 人工抽检校准复核 | 30–90 分钟 | ~$50–$200 | 监测长尾退化、数据过拟合与 Judge 漂移 |
| **线上异步抽检** | 生产流量旁路 | 全量流量的 0.5%–2% | 轻量专职 Judge + 用户隐式信号（重试 / 放弃 / 转人工） | 分钟级异步 | ~$10–$50/天（按日 100 万请求、1% 抽检计） | 捕获线上分布漂移并回流新 bad case |

**快速估算公式**：
- **单切片置信区间经验上界**：二元通过率的 95% 置信区间半宽最保守上界为 $\pm 0.98 / \sqrt{N}$（$p = 0.5$ 时）。因此单个高危切片若只有 $N = 25$ 条，半宽高达 $\pm 19.6\text{pp}$；通常需要 $N \ge 100$（半宽 $\le \pm 9.8\text{pp}$）配合**同题配对比较**（利用正相关方差缩减 $\text{Var}(y_{\text{new}} - y_{\text{base}}) = \text{Var}(y_{\text{new}}) + \text{Var}(y_{\text{base}}) - 2\text{Cov}$，典型可将所需样本量缩减约 2–4 倍），才能在可接受噪声内判断小幅回归。
- **确定性短路省费公式**：若前置确定性规则拦截了比例为 $r_{\text{hard}}$ 的无效输出，后续昂贵 Judge 的调用量直接降为 $(1 - r_{\text{hard}}) \times N \times k$，且消除了“格式错乱输出仍消耗裁判 token 并可能被误判高分”的双重风险。

## 常见误区

- **只看公开榜单选模型**：榜单分数高不代表在你的数据和提示词上表现好。
- **用 BLEU / ROUGE 评开放式生成**：重叠度高不等于更正确或更有帮助，措辞不同的好答案反而会被扣分。
- **跑一次就下结论**：忽略随机性，把噪声当成改进或回归。
- **只看平均分**：整体分数持平时，可能某个高价值切片已经明显退化。
- **评测集一成不变**：长期针对同一批用例调参，等于在评测集上过拟合。
- **评测与生产不一致**：评测时使用的提示词、模型参数或检索配置与线上不同，结论就无法迁移到线上。

## 面试视角

- 高频问法：
  - “你们的 LLM 应用怎么做评测？离线和在线分别怎么做？”（→ `q.eval.0001`）
  - “改了提示词或换了模型，怎么确定没有变差？”（→ `q.eval.0002`）
  - “没有标准答案的生成任务怎么评？为什么 ROUGE 提升了用户却更不满意？”（→ `q.eval.0003`）
  - “离线评测胜率高达 88%、上线后满意度却暴跌，如何从代码与数据层排查评测流水线的偏差与泄露？”（→ `q.eval.0013`）
- 回答框架：**先说评测要回答什么决策 → 评测集怎么来、怎么覆盖 → 评分器组合（确定性 → 参考 → judge → 人工）→ 离线门禁 + 在线监控 → 统计与噪声 → 如何持续更新评测集**。最好能举出自己项目中的切片和失败案例。

## 动手

- 实验 `ex.eval.judge-agreement`（`exercises/eval/judge-agreement/`，约 45 分钟）：在 20 条金标集上计算原始一致率、Cohen's kappa、混淆矩阵与位置翻转率，体会“不能只看单一一致率”的统计陷阱。
- 排障实验 `ex.eval.debug-inflated-judge`（`exercises/eval/debug-inflated-judge/`，约 55 分钟）：真实生产排障沙盒，排查一套离线胜率 88% 却导致线上事故的评测门禁流水线，亲手修复 Few-shot 数据泄露、位置偏差与 Rubric/校准缺失并打通确定性发布门禁。
- 延伸实践：可以参考 Claude Cookbooks 的 `misc/building_evals.ipynb`，为一个小任务写 20 条用例，分别用确定性检查和 LLM 打分各实现一个评分器，并比较两者的结论。

## 参考来源

- [AI Engineering 配套资源：章节摘要（第 3、4 章）](https://github.com/chiphuyen/aie-book/blob/main/chapter-summaries.md) — `src.aie-book`（精确评估与主观评估、公开基准的局限、评测流水线）
- [Your AI Product Needs Evals](https://hamel.dev/blog/posts/evals/) — `src.hamel-evals`（分层评测与先看数据）
- [Define success criteria and build evaluations](https://docs.claude.com/en/docs/test-and-evaluate/develop-tests) — `src.claude-docs-eval`（定义成功标准、评分方式的选择）
- [Demystifying evals for AI agents](https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents) — `src.anthropic-agent-evals`（能力评测与回归评测、正反例平衡）
- [Claude Cookbooks: building_evals.ipynb](https://github.com/anthropics/claude-cookbooks/blob/main/misc/building_evals.ipynb) — `src.claude-cookbooks`
- [OpenAI Cookbook: Getting Started with OpenAI Evals](https://github.com/openai/openai-cookbook/blob/main/examples/evaluation/Getting_Started_with_OpenAI_Evals.ipynb) — `src.openai-cookbook`
