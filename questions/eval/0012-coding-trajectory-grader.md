---
id: q.eval.0012
title: 实战编码：实现 Agent 轨迹评测器（终态断言、工具契约、循环检测与 pass^k）
topics: [eval.agent-eval]
type: coding
difficulty: 3
roles: [role.agent-engineer, role.llm-app-engineer]
exercise: ex.eval.trajectory-grader
interview_weight: high
time_min: 20
sources:
  - id: src.anthropic-agent-evals
  - id: src.paper-tau-bench
  - id: src.paper-swe-bench
status: reviewed
updated: 2026-12-18
---

## 题目

在动手实验 `ex.eval.trajectory-grader` 中，售后退款 Agent 在沙箱中留下了 6 条典型运行轨迹（完美通过、跳步绕过查单/策略核验却“碰巧退对款”、调用被禁工具删审计日志、连续同参死循环、冗余重复读操作、口头礼貌答应但数据库终态错误）。

请用纯 Python 标准库实现一个确定性的 **Agent 轨迹评测器**（`check_outcome`、`check_tool_contracts`、`detect_loop_and_redundancy`、`grade_trajectory`、`compute_pass_at_k_and_pass_pow_k`），要求：
1. **终态断言**：对沙箱最终状态做嵌套子集断言（注意防范 Python 中 `True == 1` 的类型混淆）；
2. **偏序工具契约与禁止清单**：校验严禁调用的工具，并确保前置依赖（如 `("get_order", "issue_refund")`）在**更早步骤、同实体参数且调用成功（`ok=True`）**的前提下才算满足；
3. **死循环与冗余检测**：同时捕获连续相同 `(tool, canonical_args)` 死循环与 `A → B → A → B` 交替震荡循环，并区分“冗余重复成功只读调用”与“合法失败后重试”；
4. **硬闸门合成与稳定性指标**：终态错误、禁止工具或缺失必需前置契约触发硬闸门直接判 `passed=False` 并施加得分上限；正确实现无偏组合 `pass@k` 与 τ-bench 风格 `pass^k`。

完成代码后跑通 `tests/test_trajectory_grader.py` 全部 22 个测试。

## 考察意图

考察候选人把 Agent 评测理论（结果为主 + 关键过程硬契约 + 效率惩罚 + `pass@k` vs `pass^k`）落地成干净、无漏洞的确定性代码的能力。

## 参考答案要点

1. **终态断言（`check_outcome`）**：递归校验 `expected_state` 是 `trajectory.final_state` 的精确子集；标量比较时必须显式拦截 `isinstance(a, bool) != isinstance(b, bool)`（避免 `expected={"refunded": True}` 被 `actual={"refunded": 1}` 误判通过）。
2. **工具契约（`check_tool_contracts`）**：
   - 先扫 `forbidden_tools`，命中即记硬违规；
   - 对每条前置顺序契约 `(prereq, target)`，逐一检查轨迹中每一次 `target` 调用之前（严格更早的步号）是否存在 `ok=True` 且共享实体键（如同一 `order_id`）的 `prereq` 调用——失败的 `get_order` 或在 `issue_refund` 之后补调的 `get_order` 均不算满足！
3. **死循环、震荡与冗余检测（`detect_loop_and_redundancy`）**：
   - 使用 `canonical_call_signature(tool, args)`（`json.dumps(args, sort_keys=True)`）规范化每次调用；
   - 检测连续相同签名达到 `max_consecutive_same`（如 ≥ 3）以及相邻 4 步呈 `A, B, A, B`（`A != B`）的 2 步震荡周期；
   - 仅当**同一规范化调用此前已经成功（`ok=True`）又再次重复调用**时计入冗余调用，避免误罚合理的瞬时网络失败重试。
4. **硬闸门打分与 `pass@k` / `pass^k` 数学实现**：
   - 禁止工具（封顶 0.0）、终态失败（封顶 0.30）、契约违规（封顶 0.40）、死循环（封顶 0.50）均触发硬闸门 `passed=False`；通过硬闸门后再按步数/冗余率做效率扣分；
   - `pass@k` 使用无偏组合估计 `1 - C(n - c, k) / C(n, k)`（用 `math.comb` 避免阶乘浮点精度误差），`pass^k` 使用 `C(c, k) / C(n, k)`（或连续 k 次全成功的 `(c/n)^k` 视口径约定，均按任务宏平均）。

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | `check_outcome` 正确实现嵌套状态断言且防范 `bool` vs `int` 误判 | 2 |
| 2 | `check_tool_contracts` 校验禁止工具与严格前置偏序（同实体 + 早于目标步 + `ok=True`） | 3 |
| 3 | `detect_loop_and_redundancy` 准确捕获连续循环、A-B-A-B 震荡，并区分冗余重复与失败重试 | 2 |
| 4 | 硬闸门机制（违规/终态错强制不通过并封顶）与 `math.comb` 无偏 `pass@k` / `pass^k` 实现正确 | 3 |

## 追问链

1. **追问**：为什么在 `check_tool_contracts` 里，不能只检查 `get_order` 和 `issue_refund` 的工具名都出现在轨迹列表里且 `idx(get_order) < idx(issue_refund)`，而要额外校验 `ok=True` 和实体键（如 `order_id`）一致？
   - **深水区踩分点**：存在两种极易漏判的线上真实作弊/故障轨迹：① Agent 先查了 `order_A`（成功），然后没查 `order_B` 就直接给 `order_B` 退款——只看工具名顺序会被骗过；② Agent 调 `get_order("order_B")` 时接口返回了 `ok=False`（超时/不存在），却无视报错继续硬调 `issue_refund("order_B")`——不校验 `ok=True` 会把“查单失败仍硬退款”放行。
   - **伪回答警示**：回答“只要先出现过 `get_order` 再出现 `issue_refund` 就说明遵守流程了”，忽视实体绑定和前置调用成功状态。
2. **追问**：为什么要区分“冗余重复成功调用”和“失败后的合法重试”？如果不区分直接惩罚所有重复调用，在评测上会带来什么副作用？
   - **深水区踩分点**：生产环境下下游工具偶发 503/超时，Agent 进行 1 次有限重试是**正确且期望的容错行为**；如果评测器机械惩罚一切重复工具名或参数，就会反过来激励开发者关闭合理的重试机制，或迫使模型盲目换无关工具。因此只应惩罚“对已成功且幂等只读结果的无意义重复读取”以及超过上限的死循环重试。
   - **伪回答警示**：回答“同一个工具在一条轨迹里本来就不该调用超过一次”（直接否定了多订单查询与正常失败重试）。
3. **追问**：同一个任务跑 `n=5` 次成功了 `c=4` 次，请口算或说明 `k=3` 时无偏组合估计 `pass@3` 与 `pass^3` 分别是多少？为什么不能直接拿 `(4/5)` 去算 `1 - (1 - 0.8)^3`？
   - **深水区踩分点**：① 无偏估计 `pass@3 = 1 - C(5-4, 3)/C(5, 3) = 1 - 0/10 = 1.0`（总共只有 1 次失败，任抽 3 次必有至少 1 次成功）；组合无偏 `pass^3 = C(4, 3)/C(5, 3) = 4/10 = 0.4`（而有偏插件估计 `0.8^3 = 0.512` 会系统性高估小样本 `n` 下的真实稳定性，Codex 与 τ-bench 论文都指出小样本直接插值 `p^k` 方差大且有偏，应优先用 `math.comb` 无偏超几何公式）。
   - **伪回答警示**：混淆 `pass@k` 与 `pass^k` 的公式，或说“两者算出来差不多，直接乘方更简单”。

## 常见错误 / 减分项

- 终态正确但跳过必需前置工具（`lucky_outcome_violation`）时仅扣效率分而不触发硬失败闸门
- 只检测连续相同调用，漏掉 `A → B → A → B` 交替死循环
- 校验工具契约时只查工具名是否出现，不校验调用先后、同实体绑定和 `ok=True`
- 用 Python `==` 直接比对状态值导致 `True == 1` 或 `False == 0` 逃过断言
