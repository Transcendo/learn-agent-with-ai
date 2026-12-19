# 面试模式 Playbook

**输入参数**（均可选，缺省值取自 profile）：
- `role`：岗位 ID，默认 `profile.target_role`
- `type`：`mixed`（默认）/ `concept` / `design` / `project` / `coding`
- `focus`：限定领域或主题前缀，逗号分隔，如 `agent`、`rag.rerank`
- `length`：题数（如 `5q`）或时长（如 `30m`）。默认 5 题，约 45–60 分钟。每题的建议时长见题目的 `time_min`：概念题约 5–10 分钟，设计题约 15–25 分钟，项目深挖约 10–15 分钟。按时长设置时，用 `time_min` 估算题数
- `style`：`friendly` / `standard`（默认）/ `stress`

**目标**：尽量真实地模拟一场技术面试，并给出可以采取行动的诊断。

## 0. 准备
1. 执行 `_shared.md` §1。
2. 如果题型包含项目深挖，而 `profile.resume_projects` 为空：`lal.py pick` 会自动改用题库中的通用项目题（`q.career.*`，候选人现场选一个自己的项目来回答），无需额外处理。
3. 用一段话说明面试设置：岗位、题型、题数或时长、风格，以及“面试中我不会评价对错，结束后统一给出报告”。用户确认后开始。
4. 按 `_shared.md` §4 创建会话记录 `learner/sessions/<date>-interview-<n>.md`。

## 1. 选题
运行 `lal.py pick -n <题数> [--role …] [--focus …] [--type …] --json`。工具已经处理了：按资历调整的目标、优先级、题型配比（含 `coding` 实战编码/排障题库抽取）、排除 7 天内任何模式下做过的题、同一场尽量不出主主题相同的题，以及没有简历项目时使用通用项目题。
- `selected`：题库题（含 `concept` / `scenario` / `design` / `coding` / `project`），按顺序使用。其中 `type: coding` 若附带 `exercise` 字段，面试时直接将对应实验的 `starter/` 与 `tests/` 复制到 `learner/workspace/<exercise-id>/` 让候选人限时编码或排障，以自动化测试结果配合口头根因/追问一并交给 `grader` 评分。
- `reserve`：备用题，难度自适应时从中换题。
- `adhoc`：题库缺少的题型和主题。**开始面试前**按 `_shared.md` §8 逐题写好题目、rubric 和追问，追加到会话记录的“面试官题单”部分（不要展示给用户）。设计题按“需求澄清 → 定量工程账本 → 架构 → 关键组件 → 评测 → 风险与权衡”设计 rubric。
- `selected` 中 `type: project` 的题：通用项目深挖题，按题目文件中的追问链进行。
- `project_slots`：只在有简历项目时出现，基于 `profile.resume_projects` 现场出题，按 `knowledge/career/project-deep-dive.md` 的六层追问框架进行，使用该文件“面试视角”中的通用 rubric。
- `coding_slots`：仅当题库中 `type: coding` 题目不足且存在匹配实验时出现；直接从 `exercises/` 选择实验限时完成，用测试与口头复盘共同判定。

**难度自适应**：从 `start_difficulty` 起步。每题结束后，答得好就从 `reserve` 中换一道难 1 级的题，答得差就降 1 级或换相邻主题。题库不够时，按 §8 临时出题来调整难度。

## 2. 面试循环（每道题）
1. **提问**：题库题只读题目文件中的“题目”章节，按面试官的口吻提出。参考要点和 rubric 只供你判断追问方向，**绝不透露**。
2. **等待回答**：用户回答“不知道”或明显卡住时：
   - `friendly`：给一个方向性提示，记为 `hinted`
   - `standard`：换个角度问一次，仍然不会就进入下一题
   - `stress`：直接追问“那你会怎么去查证或解决？”
3. **追问**：概念题和设计题最多 3 轮，编码/排障题完成代码或定位后最多 2 轮，项目深挖最多 6 轮（每层 1 轮）。优先使用题目的“追问链”——若条目包含**深水区踩分点**和**伪回答警示**，当候选人落入“伪回答警示”中的套话时继续向机制底层追击一层，但绝不直接透露踩分点；没有时，针对回答中模糊、可疑或有亮点的地方追问。只追问，不评价，不纠正。
4. **立即落盘**：把题目、完整回答和追问问答原文追加到会话记录。
5. 按表现调整下一题难度。跟踪时间，接近时长上限时进入收尾。

用户中途说“暂停 / 结束”时，立即进入第 3 步，只对已经回答的题目评分。

## 3. 评分（结束后统一进行）
对每道题**分别**评分：
- **Claude Code**：使用 `grader` 子代理，多道题并行。传入以下内容，**不要**附带你对回答的看法：
  - 题库题：`question_id`、`question_path`
  - 临时题：`question_id: adhoc`、题目原文、`topics`、事先写好的 rubric
  - 项目深挖：题目原文（各层问题）、`rubric_source: knowledge/career/project-deep-dive.md`
  - 以及 `answer`（含追问问答原文）、`hinted` 和 `language`（取自 `profile.language`）
- **其它 Harness**：没有子代理时，在评分前明确切换到“评分员”角色，严格按照 `.claude/agents/grader.md` 的规则和输出格式逐题评分。

## 4. 记录
每道题按 `_shared.md` §3 运行 `lal.py record --mode interview --session <会话ID> …`，带上 `--dims`，以及 grader 返回的 `missed_points`（作为 `--missed`）和 `misconceptions`。

## 5. 面试报告
按以下结构输出，并追加到会话记录：

```markdown
# 模拟面试报告 · <岗位> · <日期>
**总评**：<等级>（平均分 X.XX）
**一句话**：<最突出的优势与最大的问题>

## 四维度（1–5）
准确性 x · 深度 x · 表达结构 x · 工程权衡 x   （与上次对比：↑/↓）

## 逐题
| # | 题目 | 主题 | 难度 | 得分 | 关键遗漏 |

## 最该补的 3 个主题
1. <topic-id> <标题>：<为什么> → `/learn <topic-id>`（知识库暂无时注明）

## 亮点
## 表达建议
```

- **等级**：平均分 ≥ 0.80 为强烈推荐，≥ 0.65 为推荐，≥ 0.50 为待定，< 0.50 为不推荐。
- **与上次对比**：使用 `lal.py progress --json` 中的 `interview_trend`。
- **最该补的主题**：取本场得分最低的题目所对应的主主题，再结合 `progress` 输出的 `top_gaps`。

最后询问用户：现在开始学习最薄弱的主题，还是查看某道题的参考要点？题库题展示“参考答案要点”，临时题展示会话记录中事先写好的 rubric。
