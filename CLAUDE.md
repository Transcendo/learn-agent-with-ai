@AGENTS.md

## Claude Code 专属说明

- **入口命令**：`/learn`、`/interview`、`/recall`、`/progress`、`/ingest`（定义在 `.claude/skills/`，内部都指向 `playbooks/`）。用户用自然语言表达同样意图时，也按 AGENTS.md 的路由执行。
- **面试和检查点评分必须使用 `grader` 子代理**（`.claude/agents/grader.md`）：每道题单独调用一次，多道题可以并行。传入的内容见 `playbooks/interview.md` 第 3 步（题目或 rubric、回答原文、是否有提示），**不要**传入你对回答的看法。
- **学习状态只通过 `python3 tools/lal.py` 读写**（见 `playbooks/_shared.md` §0），不要手工修改 `learner/*.json`。
- **收录时的大量阅读交给 `curator` 子代理**（`.claude/agents/curator.md`），主对话只负责审阅计划和最终 diff。
- **建档、选择题型、选择主题等有限选项的提问**，优先使用 AskUserQuestion 工具，减少用户打字。
- 不要执行 `git add learner/` 或任何会提交 `learner/` 的操作。
