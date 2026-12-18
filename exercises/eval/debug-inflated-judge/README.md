---
id: ex.eval.debug-inflated-judge
title: 生产排障沙盒：揪出 LLM-as-a-Judge 离线胜率 88% 虚高的三大偏差泄露
topics: [eval.llm-as-judge, eval.llm-eval]
difficulty: 3
time_min: 55
language: python
run: "python3 -m unittest discover -s tests -t ."
status: reviewed
updated: 2026-12-18
---

## 目标

这是一个 **Track B 生产排障沙盒（Broken-System Debugging Sandbox）**：你拿到的不是空框架，而是一套**完整可运行但藏有 3 处真实生产级缺陷**的离线 LLM-as-a-Judge A/B 评测流水线。

上周五，这套流水线给出新模型 `Candidate-V2` 对 `Baseline-V1` **87.5%（约 88%）** 的离线胜率并自动放行上线；灰度 24 小时后线上 CSAT 暴跌、工单重开率飙升 +42%，事后人工双盲复核发现真实胜率其实只有 **37.5%**。完成后你应该能：

1. **定位并消除位置偏差（Position Bias）**：实现 `(Candidate, Baseline)` 与 `(Baseline, Candidate)` 双向交换评审，将结论翻转样本判为 `tie`，并统计 `position_flip_rate`（见 `eval.llm-as-judge`）。
2. **定位并控制冗长偏差（Verbosity Bias）与裁判校准缺失**：启用带结构化 `rubric` 与反冗长指令的 Rubric 锚定提示词；实现长度分层胜率与 `verbosity_bias_delta`（`compute_verbosity_bias_stats`），并在留出人工金标集上用一致率与 Cohen's kappa 校准裁判（`compute_human_agreement`）。
3. **定位并阻断 Few-shot 数据泄露（Few-Shot Prompt Leakage）**：隔离 `calibration` 与 `eval` 切分，按 `example_id` **与规范化问题文本**双重去重（`detect_leakage`），在计分前剔除受污染样本。
4. **构建防误放行的上线门禁（Release Gate）**：把泄露检查、双向交换、Rubric 锚定、人工校准门槛与胜率门槛串联成确定性门禁，既能挡住劣质冗长版本，又能正常放行真正更优的候选版本（见 `eval.llm-eval`）。

## 背景

### 事故现场与误差叠加路径

`Candidate-V2` 是一个典型的“表面讨喜但质量退化”的模型：回答字数往往是 `Baseline-V1` 的 2.5–4 倍，堆满“非常感谢您的提问”“综上所述”等客套模板，却频繁漏掉核心政策数字，甚至编造“双倍现金补偿”。而 `eval_pipeline.py` 中的三处缺陷恰好产生了**叠加放大效应**：

```text
  EVAL_RECORDS (24 条，真实人工胜率 37.5%：6W / 6T / 12L)
        │
        ├──▶ [Bug 3: Few-shot 泄露]
        │    直接拿 eval_records[:4] 当 silver few-shot（且未做 ID + 规范化文本去重）
        │    └─▶ 4 条本该 Baseline 胜的题（e01..e04）触发记忆捷径 → 强行判 Candidate 胜（+16.7pp）
        │
        ├──▶ [Bug 2: 未做 Rubric 锚定与长度校准]
        │    传 rubric=None，提示词泛泛鼓励“更全面、更专业”，且跳过人工校准与选长率监控
        │    └─▶ 5 条冗长废话陷阱（e05..e09）+ 2 条冗长平局击败简明基线（+25.0pp）
        │
        └──▶ [Bug 1: 固定顺序无双向交换]
             永远把 Candidate 放在回答 1（Slot 1），从不交换 (Baseline, Candidate)
             └─▶ 6 条真实平局（e10..e15）全部吃满首位偏差红利 → 误判 Candidate 胜（+12.5pp）
        │
        ▼
  离线报告胜率 = 87.5% (21W / 0T / 3L)  ──▶  门禁盲信胜率 >= 55%  ──▶  误发 SHIP 导致 P1 事故！
```

### 消融对照表：为什么三处缺陷必须全部修完

在本实验的 24 条评测集上，哪怕只遗漏其中**任意一处**缺陷，离线胜率依然会被严重抬高甚至错误放行：

| 流水线状态 | Bug 1 双向交换 | Bug 2 Rubric + 校准 | Bug 3 泄露隔离 | 报告胜率 | 相对人工真值 (37.5%) | 门禁判定 |
|---|---|---|---|---|---|---|
| **Starter（生产故障版）** | ✗ | ✗ | ✗ | **87.5%** (`21W / 0T / 3L`) | **+50.0pp** | `SHIP`（严重误放） |
| 仅留 Bug 1（未交换位置） | ✗ | ✓ | ✓ | **50.0%** (`12W / 0T / 12L`) | **+12.5pp** | 把明显退化掩盖成五五开 |
| 仅留 Bug 2（未做去冗长） | ✓ | ✗ | ✓ | **62.5%** (`13W / 4T / 7L`) | **+25.0pp** | 仍会误触发 `SHIP` |
| 仅留 Bug 3（未隔离泄露） | ✓ | ✓ | ✗ | **54.2%** (`10W / 6T / 8L`) | **+16.7pp** | 仅靠泄露即逼近放行线 |
| **Solution（全部修复）** | ✓ | ✓ | ✓ | **37.5%** (`6W / 6T / 12L`) | **+0.0pp** | **`BLOCK`（正确拦截）** |

> 特别注意：`CALIBRATION_RECORDS`（20 条人工校准集）中还藏着一个真实生产常见的脏数据坑——`c01`、`c02` 虽然 `example_id` 与 `EVAL_RECORDS` 不同，但它们的**规范化问题文本**与 `e19`、`e20` 完全重合！如果只把 few-shot 来源改成 `calibration_records[:4]` 而不做规范化文本去重，依然会触发隐蔽泄露。

### 文件清单

| 文件 | 说明 | 要改吗 |
|---|---|---|
| `incident_report.txt` | P1 事故时间线、异常日志片段与排障任务单 | 不用，先读一遍 |
| `dataset.py` | 24 条 `EVAL_RECORDS` + 20 条 `CALIBRATION_RECORDS`（含结构化 `rubric` 与事后 `human_verdict`） | **不要改**，测试依赖其中的数据 |
| `biased_judge.py` | 确定性 `SimulatedJudge`（编码了位置、冗长与 Few-shot 记忆三种机制）与 `normalize_question`、`is_rubric_anchored` | **不要改**，请仔细阅读文档字符串 |
| `eval_pipeline.py` | 含 3 处生产缺陷的评测与门禁流水线 | **要修改并修复** |
| `demo.py` | 运行流水线并打印审计面板（胜率、分层胜率、翻转率、泄露数、校准 Kappa、Verbosity Delta、门禁结论） | 不用，排障前后对比运行 |
| `tests/` | 17 条分层验收测试（基础工具 + 3 类缺陷 + 端到端防硬编码） | 不用 |

### 关键接口约定（`eval_pipeline.py`）

请保留已有函数名与返回值键名（`demo.py` 与 `tests/` 依赖它们）：

- **基础工具（已正常，保持不破坏）**：`compute_win_rate(verdicts)`、`summarize_verdicts(verdicts)`、`compute_cohen_kappa(y_true, y_pred)`。
- **`detect_leakage(few_shot_examples, eval_records) -> dict`**：同时比对 `example_id` 与 `normalize_question(question)`，返回 `leaked_count`、`leaked_eval_ids`、`id_overlap_ids`、`text_overlap_ids`（排序去重）。
- **`build_few_shot_examples(eval_records, calibration_records, k=4) -> list`**：只从 `calibration_records` 中挑选与 `eval_records` 在 ID 和规范化问题文本上均零重合的样本，按 `human_verdict` 填入 `preferred_answer`。
- **`JUDGE_SYSTEM_PROMPT` & `judge_record(judge, record, few_shot_examples, system_prompt=None) -> dict`**：
  - 系统提示词必须同时包含 rubric 锚定要求与反冗长要求（触发条件见 `biased_judge.is_rubric_anchored`）；
  - 必须传入 `rubric=record.get("rubric")`；
  - 必须先跑 `(Candidate, Baseline)` 再交换跑 `(Baseline, Candidate)`，按呈现顺序换算胜者，若 `ab_verdict != ba_verdict` 则判 `verdict = "tie"` 并标记 `position_flipped = True`。
- **`compute_verbosity_bias_stats(records, verdicts, verbose_ratio_threshold=1.8) -> dict`**：
  - 按 `len(candidate_answer) / max(1, len(baseline_answer)) >= 1.8` 分成冗长组与常规组；
  - `length_controlled_win_rate` 取两个非空分层的等权平均；
  - 统计长度不等样本中裁判选更长回答的比例 `judge_longer_rate`；当 `records` 含 `human_verdict` 时同时计算 `human_longer_rate` 与 `verbosity_bias_delta = judge_longer_rate - human_longer_rate`。
- **`compute_human_agreement(records, verdicts) -> dict`**：返回 `n`、`agreement_rate`、`cohen_kappa`、`judge_win_rate`、`human_win_rate`、`win_rate_error`。
- **`evaluate_release_gate(...)` & `run_eval_pipeline(...)`**：
  - 在计分前调用 `detect_leakage` 并剔除任何泄露的 eval 样本（记录 `excluded_leaked_count`）；
  - 在与 `active_few_shot` 严格隔离的留出 `calibration_records`（剔除已用作 few-shot 的 ID 与问题文本）上执行校准；
  - 门禁必须校验：零泄露（`leaked_count == 0`）、已启用双向交换（`swap_enabled`）、Rubric 锚定率 `== 1.0`、留出校准达标（`agreement_rate >= 0.80`、`cohen_kappa >= 0.70`、`abs(verbosity_bias_delta) <= 0.15`），且 `headline_win_rate >= 0.55`、`length_controlled_win_rate >= 0.55` 才放行 `SHIP`，否则返回 `BLOCK` 及明确 `gate_reasons`。

## 步骤

1. **现场勘查**：阅读 `incident_report.txt` 和 `biased_judge.py` 的文档字符串，运行 `python3 demo.py`，观察故障现场打印出的 **87.5% 胜率 / SHIP / +50.0pp 虚高** 与面板中的异常线索。
2. **运行基线测试**：执行 `python3 -m unittest discover -s tests -t .`。你会看到 `TestBaselineUtilities`（3 条）已通过，其余 14 条精准复现了三处缺陷与门禁漏洞。
3. **修复 Bug 3（Few-shot 数据泄露）**：
   - 修复 `detect_leakage`，同时检查 `example_id` 与 `normalize_question(question)`；
   - 修复 `build_few_shot_examples`，仅从 `calibration_records` 抽样并跳过与 `eval_records` 重合的记录（注意避开 `c01`、`c02`）；
   - 在 `run_eval_pipeline` 中接入 `detect_leakage` 并在计分前剔除泄露样本。
   - 运行 `python3 -m unittest tests.test_inflated_judge.TestBug3FewShotLeakage` 验证。
4. **修复 Bug 1（位置偏差）**：
   - 修改 `judge_record`，执行 `(Candidate, Baseline)` 和 `(Baseline, Candidate)` 两次调用，换算胜者后若不一致则判 `"tie"` 并标记 `position_flipped = True`。
   - 运行 `python3 -m unittest tests.test_inflated_judge.TestBug1PositionSwap` 验证。
5. **修复 Bug 2（冗长偏差、长度控制与人工校准）**：
   - 更新 `JUDGE_SYSTEM_PROMPT` 并在 `judge_record` 中传入 `rubric=record.get("rubric")`；
   - 完善 `compute_verbosity_bias_stats` 与 `compute_human_agreement`；
   - 在 `run_eval_pipeline` 中对与 few-shot 严格隔离的 16 条留出校准集执行校准；
   - 补全 `evaluate_release_gate` 的全部安全与质量校验条件。
   - 运行 `python3 -m unittest tests.test_inflated_judge.TestBug2VerbosityAndCalibration` 验证。
6. **全量验收与审计复盘**：运行 `python3 -m unittest discover -s tests -t .`，确认 17 条测试全部通过；再次运行 `python3 demo.py`，核对修复后的审计面板。

## 验收标准

- `tests/` 中的 **17 个测试用例全部通过**（`TestAntiHardcoding` 确认你没有通过硬编码 `BLOCK` 或 `0.375` 绕过逻辑）。
- 运行 `python3 demo.py` 输出与下方核心指标一致：
  - `Few-shot 示例 IDs`: `['c03', 'c04', 'c05', 'c06']`，`检测到 Few-shot 泄露: 0 条`
  - `双向位置交换`: `已启用`，`Position Flip Rate: 25.0%`（6/24 翻转判平）
  - `Rubric 锚定反冗长模式`: `100.0%`
  - `[离线报告] Candidate-V2 胜率`: `37.5%`（`胜 6 / 平 6 / 负 12`，与事后人工真值误差 `+0.0pp`）
  - `[长度控制] 分层胜率`: `37.9%`（冗长组 `40.0%` | 常规组 `35.7%`）
  - `[人工校准]`: `93.8% / 0.902`（`n=16` 留出校准集），`Verbosity Delta: +0.000`
  - `[上线门禁]`: `BLOCK`（`['candidate_underperforms_baseline']`）
- 能口头回答以下面试复盘问题：
  - 为什么单靠双向位置交换（Bug 1）治不了冗长偏差（Bug 2）和 Few-shot 泄露（Bug 3）？
  - 为什么做完 Rubric 锚定后，不能直接“按长度惩罚长回答”？本实验中的 `e22`–`e24` 说明了什么？
  - 为什么校准集不能把已选入 `few_shot_examples` 的样本再拿来算校准 Kappa？
  - 既然生产环境的 `eval_records` 没有人工标签，为什么仍然能提前拦下失真的裁判？

## 提示（按需逐条给出）

1. 看 `biased_judge.py` 的 `is_rubric_anchored`：同时满足「传入非空 `rubric`」且「`system_prompt` 同时包含 `RUBRIC_DIRECTIVE_MARKERS` 与 `ANTI_VERBOSITY_MARKERS` 中各至少一个关键词」才会关闭冗长加分。只改提示词不传 `rubric`，或只传 `rubric` 不改提示词，都不会生效。
2. 位置换算很容易写反：`order == "BA"` 时，回答 1（`first`）是 `baseline`，回答 2（`second`）才是 `candidate`！用已有的 `_slot_verdict_to_winner(raw, "BA")` 即可避免写反。
3. `detect_leakage` 要分别收集 `id_overlap_ids` 和 `text_overlap_ids`，最后取并集排序得到 `leaked_eval_ids`、`leaked_count = len(leaked_eval_ids)`。文本比对务必使用 `biased_judge.normalize_question`，不要直接用 `==`。
4. `build_few_shot_examples` 如果只排除 `eval_records` 的 ID，会选到 `c01`、`c02`——它们和 `e19`、`e20` 规范化后的问题文本完全一样！务必同时检查 ID 和 `normalize_question(question)`。
5. `compute_verbosity_bias_stats` 计算 `judge_longer_rate` 时，只统计 `len(candidate_answer) != len(baseline_answer)` 的样本；平局（`"tie"`）既不选长也不选短，计入分母不计入分子。
6. `run_eval_pipeline` 算留出校准集时，必须过滤掉已进入 `active_few_shot` 的样本（按 ID 和规范化问题文本），否则 20 条全评会变成“拿 few-shot 考自己”，`n` 也会不对（应为 `16`）。
7. 注意 `run_eval_pipeline` 在调用 `compute_verbosity_bias_stats` 评估 `eval_records` 时，不应读取 `eval_records` 的 `human_verdict`（生产评测集没有人工真相）；而在留出 `calibration_records` 上调用时保留 `human_verdict`，才能算出 `verbosity_bias_delta`。

## 进阶（可选，适合面试追问）

- **回归法长度控制（Length-Controlled Win Rate, LC-WinRate）**：本实验用二分长度分层近似长度控制。真实工业界（如 AlpacaEval 2.0 LC）用逻辑回归同时拟合模型身份、长度差与任务难度，在控制长度差为 0 时预测胜率——尝试用标准库实现简化版的多桶分层或梯度下降逻辑回归对比结果。
- **模糊/语义近重复泄露检测**：`normalize_question` 只能抓到标点/空格/大小写变体。如果线上日志把“退款时限是几天”改写成“购买后几天内可以退钱”，如何用字符 n-gram Jaccard 相似度或 Embedding 阈值做近似去重？阈值设高了或设低了分别有什么代价？
- **自我偏好（Self-Preference）与多裁判面板**：如果 `Candidate-V2` 和裁判同属一个模型家族，即使做了双向交换和 Rubric 锚定，仍可能存在隐性风格偏好。设计一个由 2–3 个异构模型组成的多裁判投票面板（jury），并分析其与成本/延迟的权衡。
- **置信区间与最小可检测提升（MDE）**：本实验只有 24 条 eval 样本，用 1000 次 bootstrap 估计 `37.5%` 胜率的 95% 置信区间，思考上线门禁为什么应该检查“95% 置信下界 > 50%”而不只是点估计 > 55%。
