---
id: q.eval.0013
title: 实战排障：揪出 LLM-as-a-Judge 离线胜率 88% 虚高的三大偏差泄露
topics: [eval.llm-as-judge, eval.llm-eval]
type: coding
difficulty: 3
roles: [role.agent-engineer, role.llm-app-engineer]
exercise: ex.eval.debug-inflated-judge
interview_weight: high
time_min: 20
sources:
  - id: src.paper-mt-bench-judge
  - id: src.paper-llm-not-fair-evaluators
  - id: src.eugeneyan-llm-evaluators
status: reviewed
updated: 2026-12-18
---

## 题目

在排障沙盒 `ex.eval.debug-inflated-judge` 中，模型升级评审刚出了一起严重离线评测事故（见 `incident_report.txt`）：
- 离线自动裁判给出新候选模型 `Candidate-V2` 对基线 `Baseline-V1` 的胜率高达 **87.5%**（`21W / 0T / 3L`），门禁果断放行 **`SHIP`**；
- 上线后用户满意度却暴跌，事后人工双盲复核发现真实胜率其实只有 **37.5%**（`6W / 6T / 12L`）——离线虚高整整 **+50 个百分点**！

请阅读 `starter/eval_pipeline.py`、`dataset.py` 与 `biased_judge.py`，定位造成 +50pp 虚高的全部 3 处评测管线漏洞（固定位置偏差、无 Rubric/无校准的冗长偏好、以及 Few-shot 示例含 ID 与规范化近重复文本的数据泄露），完成最小化修复使离线胜率恢复真实水平（约 37.5%）、校准一致率达标且正确拦截 **`BLOCK`**，跑通 `tests/test_inflated_judge.py` 全部 17 个用例（含防硬编码的新优质候选 `Candidate-V3` 正常放行验证）。

## 考察意图

考察候选人是否真正具备“评测裁判本身（Eval the Evaluator）”的实战排障能力，能够从代码层而非口号层修掉位置偏差、冗长偏好与数据泄露三类最隐蔽的 LLM Judge 污染源。

## 参考答案要点

1. **修复 Bug 1 — 双向位置交换去偏（Position Swap）**：
   - 原代码固定将 `Candidate` 放在 Slot A、`Baseline` 放在 Slot B，触发裁判首位置偏好；
   - 修复为每条样本均跑 `(Candidate, Baseline)` 与 `(Baseline, Candidate)` 两次互换评估，将第二次结果反向映射回 Candidate 视角；两次判定一致时采纳结论，发生翻转时强制记为 `tie`，并统计输出 `position_flip_rate`（本沙盒中暴露 25.0% 翻转率）。
2. **修复 Bug 2 — Rubric 锚定防冗长 + 分层长度控制 + 人工金标校准**：
   - 原代码给裁判的是笼统开放提示且未传入逐题 `rubric`，导致又长又水的 Candidate-V2 吃满冗长偏差红利；
   - 修复为在 Judge Prompt 中明确写入反冗长指令（仅按事实要点判分、不奖励篇幅）并传递结构化 `rubric` 清单；同时计算按篇幅分层的 `compute_verbosity_bias_stats`（长度控制胜率与 `verbosity_delta`）以及在独立留出人工校准集上的 `compute_human_agreement`（一致率与 Cohen's kappa，本沙盒修复后达 93.8% / `κ = 0.902`）。
3. **修复 Bug 3 — Few-shot 与评测集物理隔离及规范化去重防泄露（Leakage Detection）**：
   - 原代码直接从 `eval_records[:4]` 切取 Few-shot 示例，且查重仅做原始字符串精确比较，漏掉了标点/大小写微调后的近重复校准样本（如 `c01/c02` 与 `e19/e20` 重叠）；
   - 修复为严格从独立 `calibration_records` 中抽取 Few-shot，实现 `detect_leakage` 同时检查 `example_id` 与 `normalize_question(text)`（去标点、折叠空白、统一小写），剔除任何重叠样本并确保校准留出集同样排除已用作 Few-shot 的条目（防“拿 Few-shot 自己考自己”）。
4. **发布门禁闭环（`evaluate_release_gate`）**：只有同时满足“零泄露 + 校准 Cohen's kappa 达标 + 去偏胜率显著优于基线（> 50%）”才放行 `SHIP`，正确拦截劣质的 `Candidate-V2`（`BLOCK`）并放行真正更优的 `Candidate-V3`（`SHIP`）。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | 实现双向 `(A,B)/(B,A)` 位置交换、翻转判 `tie` 与 `position_flip_rate` 统计 | 3 |
| 2 | 改为 Rubric 锚定抗冗长提示，并实现长度控制胜率与独立留出集人工一致率 / Cohen's kappa 校准 | 3 |
| 3 | 实现 Few-shot 与评测集隔离，通过 `example_id` + 规范化文本查重彻底堵死数据泄露（含近重复文本） | 2 |
| 4 | 多条件发布门禁逻辑严密，正确拦截 `Candidate-V2` 且不硬编码误杀优质 `Candidate-V3` | 2 |

## 追问链

1. **追问**：为什么在 `detect_leakage` 里，只比对 `example_id` 或原始 `question.strip()` 相等还不够，测试里专门放了 `c01/c02` 和 `e19/e20` 这类近重复样本？真实生产中还有哪些更隐蔽的评测集泄露？
   - **深水区踩分点**：真实业务里，同一条客户高频问题换了标点、多了一个空格、大小写不同或改写了主语（如“退款要几天到账？” vs “请问退款几天到账”）就会逃过 ID 和精确匹配；更隐蔽的还包括**模板级泄露**（同一工单模板只换了订单号）和**跨轮泄露**（历史把评测集打成了 SFT 数据或 Few-shot 检索库）。因此生产防泄露至少要做规范化文本哈希 + n-gram MinHash / Embedding 语义近重复阈值扫描（如余弦 > 0.90 人工复核）。
   - **伪回答警示**：回答“只要把 `train.json` 和 `test.json` 分成两个文件就不会泄露”（忽略来源相同的线上日志自然包含大量近重复提问）。
2. **追问**：在这个沙盒里，如果从 `CALIBRATION_RECORDS`（20 条）里抽了 4 条做 Few-shot 示例，然后顺手把全部 20 条拿来算 `compute_human_agreement`（裁判与人工的 Cohen's kappa），这会引入什么新错误？
   - **深水区踩分点**：引入了**校准集内自泄露（In-Sample Calibration Inflation）**！那 4 条已经被放进 Few-shot 的样本对裁判来说等于“开卷抄原题”，必然拉高表面一致率和 Kappa，掩盖裁判在未见样本上的真实偏差。因此计算裁判校准一致率必须严格在**剔除了 Few-shot 之后的纯留出校准子集（Held-out Calibration Split，本实验为剩余 16 条）**上进行！
   - **伪回答警示**：没意识到校准集本身也要再拆“Few-shot 池 vs 留出校准校验集”，答“校准集本来就是用来调裁判的，全算进去样本还多一点”。
3. **追问**：双向交换位置后，如果某裁判的 `position_flip_rate` 高达 40%（虽然翻转的都被记成 `tie` 消除了偏置），这时你能直接相信它的最终胜率结论上线吗？
   - **深水区踩分点**：**绝对不能直接相信！** 双向交换只能把**方向性位置偏差**对称抵消成 `tie`，但它无法创造信号——40% 翻转率意味着将近一半样本裁判根本分不出好坏（信噪比极低、统计功效大幅缩水，真正有差异的对比全被稀释成平局）。此时应停下来修复裁判本身：细化拆解可观察 Rubric、改用能力更强的裁判模型、或补充客观参考答案/代码断言，先把 `position_flip_rate` 压低（通常期望 < 10%–15%）再拿它做发布门禁。
   - **伪回答警示**：回答“反正不一致的都判 `tie` 了，位置偏差已经被彻底消除了，剩下的结果完全可信”。

## 常见错误 / 减分项

- 双向交换后忘记把 `(B, A)` 轮次的 `"A"`/`"B"` 胜者标签反转映射回 Candidate 视角，导致统计结果完全颠倒
- 只按 `example_id` 查重，漏掉了文本规范化近重复泄露
- 把已选作 Few-shot 的校准样本继续留在 `compute_human_agreement` 评估集合中导致校准虚高
- 只看最终胜率是否 >50% 决定 `SHIP/BLOCK`，忽略校准 Kappa 门槛与零泄露门禁
