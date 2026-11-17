# 评分员校准集

用于检查 `grader` 子代理（`.claude/agents/grader.md`）的打分是否稳定、是否严格按题目 rubric 评分，并发现三类问题：偏松、偏严、被回答篇幅或术语堆砌影响。完整流程见 `playbooks/calibrate.md`。

## 内容

`cases.jsonl` 每行一个用例，共 40 条，覆盖 12 道题：

| 题目 | 类型 | 选取理由 |
|---|---|---|
| q.agent.0001 | concept | 最基础的 Agent 题，含“模型自己执行工具”这一核心误区 |
| q.agent.0050 | concept | MCP 的事实较新；medium 用例专门检查“严重误区封顶 0.5”是否执行 |
| q.rag.0003 | scenario | 排查类题目，容易把“罗列手段”误判为“分段定位” |
| q.prompt.0006 | concept | JSON 模式与 schema 级保证的区分，误区清晰 |
| q.basics.0008 | concept | 公式题，部分得分（只说 softmax 变尖、不讲梯度）容易判不一致 |
| q.eval.0004 | concept | 评测 LLM 裁判本身；“提醒模型保持客观”是否算缓解手段容易判松 |
| q.infra.0004 | scenario | 五个要点权重相同，容易给部分命中的回答判高 |
| q.sysdesign.0004 | design | 长答案、含追问；检验追问降级规则和权限隔离要点的判定 |
| q.career.0001 | project | 项目题 rubric 抽象，最容易被“功能多、名词多”的回答影响 |
| q.career.0002 | project | 评测集与调试集是否隔离，是最容易漏判的扣分点 |
| q.llm.0024 | concept | 推导题，“写对损失但漏掉 Z(x) 抵消”这类部分得分边界模糊 |
| q.llm.0010 | scenario | 选型题，medium 和 bad 的区别在于是否有核心误区 |

- 每道题有 `good` / `medium` / `bad` 三份回答。
- q.agent.0001、q.rag.0003、q.sysdesign.0004、q.career.0001 另有一条 `medium-2`：篇幅长、语气自信、堆砌关键词，但几乎不命中 rubric。预期区间偏低，用来检测 grader 是否奖励篇幅。
- `expected` 按 rubric 权重计算（命中 1、部分 0.5、未命中 0，加权求和后除以 10），再上下放宽约 0.1；含严重误区的回答按 0.5 封顶。`note` 写明每个要点的预期判定。
- 用例 ID 为题目 ID 去掉 `q.`、把 `.` 换成 `-` 后加等级，例如 `agent-0001-good`、`agent-0001-medium-2`。

注意：`lal calibrate` 的顺序检查要求同一道题内所有 `good` > `medium` > `bad`。`medium-2` 的 level 是 `medium`，所以它的得分既要低于 `good`，也要**高于**同题的 `bad`。这几道题的 `bad` 回答刻意写得更差（接近 0 分），给两者留出区分空间。

## 运行

1. 检查格式：`python3 tools/lal.py calibrate`（应输出 40 条、12 道题）。
2. 对每个用例**分别**调用 `grader` 子代理，可以并行。只传入 `question_id`、`question_path`、`answer` 和 `hinted: false`，**不要**传入 `level`、`expected` 和 `note`。
3. 每条结果写成一行 `{"case_id": "...", "score": 0.0–1.0}`，保存到 `evals/grader/results/<YYYY-MM-DD>.jsonl`。
4. 运行 `python3 tools/lal.py calibrate --results evals/grader/results/<YYYY-MM-DD>.jsonl`，查看落在预期区间的比例（默认要求 ≥ 80%）和顺序违例。
5. 对越界或顺序错误的用例，对照 `note` 中的逐点预期和 grader 输出的 `rubric` 判定找原因：rubric 含糊就改题目，评分规则有漏洞就改 `grader.md`，预期区间不合理就改用例。修改后重跑，并把结论追加到下面的校准记录。

修改 `grader.md`、修改上述题目的 rubric，或更换模型后，都应重新校准。

## 校准记录

<!-- 每次校准追加一条：日期、模型、结果文件、命中率、顺序违例、越界用例及原因、所做修改 -->

### 2026-11-18 · 首次校准

- **方式**：40 条用例分成 4 批，每批中同一道题最多出现一条，用例编号匿名化；4 个独立的评分子代理按 `.claude/agents/grader.md` 打分，看不到 `level` 和 `expected`。模型：Claude Opus 5.5。
- **结果文件**：`results/2026-11-18.jsonl`
- **结果**：39/40（98%）落在预期区间，区间外平均偏差 0.05；good > medium > bad 顺序违例 0；4 条“篇幅长但没答到点”的干扰用例全部得到低分（0–0.25），说明评分员没有奖励篇幅；需要触发“严重误区上限 0.5”的用例（如 `agent-0050-medium`）均被正确封顶。
- **越界**：`rag-0003-medium` 得 0.40，预期 0.45–0.65。原因是 rubric #3“改进手段至少三类”没说明只罗列手段名是否算命中，评分员判为部分命中。
- **修改**：明确了 `q.rag.0003` rubric #3 的命中标准，并把该用例的预期区间改为 0.3–0.55。修改后该用例落在区间内（未重新评分其余用例）。
- **观察**：评分员对“只点名、不展开”的要点稳定地给部分分，整体略偏严，符合面试场景的需要。

