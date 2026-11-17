# 评分员校准 Playbook（维护者）

**目标**：检查 `grader` 子代理的打分是否稳定、是否与预期一致，防止评分偏松、偏严，或被回答篇幅影响。修改 `.claude/agents/grader.md`、修改题目 rubric，或更换模型之后都应重新校准。

## 校准用例

`evals/grader/cases.jsonl` 每行一个用例：

```json
{"id": "agent-0001-good", "question_id": "q.agent.0001", "level": "good", "answer": "……", "expected": [0.75, 1.0], "note": "命中全部要点"}
```

- 每道题配 `good` / `medium` / `bad` 三份回答，`expected` 是预期得分区间（0–1）。
- 回答要像真实候选人：`medium` 漏掉部分要点或有一处小错，`bad` 有核心误区或答非所问。还应包含“篇幅很长但没有命中要点”的干扰用例。
- 检查格式：`python3 tools/lal.py calibrate`

## 执行步骤

1. 运行 `python3 tools/lal.py calibrate` 确认用例格式正确。
2. 对每个用例**分别**调用 `grader` 子代理（Claude Code 中可以并行）。只传入 `question_id`、`question_path`、`answer` 和 `hinted: false`，**不要**传入 `level` 和 `expected`。
3. 把每条结果写成一行 `{"case_id": "...", "score": 0.0–1.0}`，保存到 `evals/grader/results/<YYYY-MM-DD>.jsonl`。
4. 运行 `python3 tools/lal.py calibrate --results evals/grader/results/<YYYY-MM-DD>.jsonl`，它会检查：
   - 落在预期区间的比例（默认要求 ≥ 80%）
   - 同一道题内 good > medium > bad 的顺序是否成立
5. 对越界或顺序错误的用例分析原因：
   - rubric 要点含糊 → 修改题目 rubric
   - 评分员规则有漏洞（例如奖励篇幅）→ 修改 `.claude/agents/grader.md`
   - 预期区间本身不合理 → 修改用例
6. 修改后重新执行，并把结论追加到 `evals/grader/README.md` 的校准记录中。
