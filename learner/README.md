# learner/ — 你的私有学习状态

这个目录保存**你个人**的学习档案、作答记录、掌握度、复习计划和面试报告。除本说明外，目录中的内容都被 `.gitignore` 忽略，**不会提交到仓库**。

首次运行 `/learn` 或 `/interview` 时，Agent 会从 `templates/learner/` 复制模板并帮你建档。

| 文件 | 说明 |
|---|---|
| `profile.yaml` | 目标岗位、资历、面试日期、项目经历、偏好 |
| `events.jsonl` | 每次作答的记录（事实来源，只追加） |
| `mastery.json` | 各主题掌握度 0–5（由 `tools/lal.py` 计算） |
| `review-queue.json` | 题目复习排期（由 `tools/lal.py` 计算） |
| `mistakes.md` | 错题本 |
| `sessions/` | 每次学习和面试的记录与报告 |
| `workspace/` | 动手实验的作答副本 |

想在多台设备间同步进度时，可以在**私有 fork** 中删除 `.gitignore` 里的 `learner/*` 规则。注意其中可能包含简历信息。

---

**English.** This directory holds *your* private learning state: profile, answer history, mastery, review schedule and interview reports. Everything except this README is git-ignored and never committed. The first `/learn` or `/interview` creates it from `templates/learner/`. Set `language: en` in `profile.yaml` (or just talk to the tutor in English) to learn in English.
