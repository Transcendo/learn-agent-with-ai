# 内容规范 CONTENT_SPEC

> 所有内容文件都是 **Markdown + YAML frontmatter** 或纯 YAML。新建内容时请从 `templates/` 复制模板。
> 架构背景见 [ARCHITECTURE.md](ARCHITECTURE.md) §5。

## 通用约定

- **ID 一经发布不再修改**。需要重命名时保留旧 ID 于 `aliases`。
- 主题 ID 必须先在 `curriculum/taxonomy.yaml` 登记。
- `status`：`reviewed`（已通过事实核查与 CI 校验的正式内容）/ `draft`（仅限 C 级来源待复核的草稿）/ `deprecated`（废弃，保留以兼容历史事件）。
- `level`：`L1` 入门（能说清是什么、为什么）/ `L2` 进阶（能说清原理与权衡，能动手实现）/ `L3` 深入（能做设计决策、排查问题、讲清前沿）。
- 日期格式 `YYYY-MM-DD`，文件名一律使用小写 kebab-case。
- 写作语言：中文为主，术语首次出现时附英文，如“检索增强生成（RAG）”。
- 提交前运行 `python3 tools/lal.py lint`，必须 0 错误。

### YAML 书写约定

`tools/lal.py` 只依赖 Python 标准库，自带一个 YAML **子集**解析器，因此 YAML（包括 frontmatter）只能使用以下写法：

| 支持 | 不支持 |
|---|---|
| 块映射 `key: value`、块序列 `- item`、序列中的映射 `- id: x` 换行接 `  path: y` | 锚点与别名 `&a` `*a`、合并键 `<<`、标签 `!!str` |
| 单行流式结构 `[a, b]`、`{k: v, n: [1, 2]}` | 跨多行的流式结构 |
| 单引号或双引号字符串、整数、浮点数、`true/false`、`null/~` | 多文档 `---` 分隔（frontmatter 除外） |
| `>` / `|` 块标量（可带 `-`） | 复杂键 `? key` |
| 行尾 `#` 注释（`#` 前需有空格） | |

值中包含 `: `（冒号加空格）、以 `[` `{` `#` `'` `"` 开头，或包含 `, ] }` 且位于流式结构中时，必须加引号。

---

## 1. 知识点 Note — `knowledge/<domain>/<topic>.md`

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| `id` | ✓ | string | 主题 ID，如 `agent.loop`，与文件路径对应 |
| `title` | ✓ | string | 标题 |
| `level` | ✓ | L1/L2/L3 | 难度层级 |
| `prerequisites` | ✓ | string[] | 前置主题 ID，可以为空数组 |
| `tags` | | string[] | 检索用标签 |
| `aliases` | | string[] | 别名或旧 ID |
| `interview_weight` | ✓ | high/medium/low | 面试高频程度 |
| `sources` | ✓ | object[] | `{id: src.xxx, path?: 文件路径, anchor?: 章节}`，至少 1 条（`career.*` 等通用方法类可以为空，需在“参考来源”中说明） |
| `related_questions` | | string[] | 题目 ID |
| `related_exercises` | | string[] | 实验 ID |
| `status` | ✓ | enum | draft / reviewed / deprecated |
| `updated` | ✓ | date | 最后修改日期 |

**正文必备章节**（顺序固定）：
1. `## TL;DR` — 1–3 句话说清是什么、解决什么问题
2. `## 为什么需要它` — 动机与背景
3. `## 核心原理` — 机制、流程，可附图或伪代码
4. `## 关键细节与变体`
5. `## 工程实践与权衡` — 适用场景、代价、替代方案、落地坑点
6. `## 常见误区`
7. `## 面试视角` — 高频问法与回答框架，链接题目 ID
8. `## 动手` — 链接实验或最小代码，没有时写“暂无”
9. `## 参考来源` — 与 frontmatter 的 `sources` 对应，写出可读的标题和链接

---

## 2. 题目 Question — `questions/<domain>/<nnnn>-<slug>.md`

| 字段 | 必填 | 类型 | 说明 |
|---|---|---|---|
| `id` | ✓ | string | `q.<domain>.<nnnn>`，同领域内顺序编号 |
| `title` | ✓ | string | 简短标题（用于列表展示） |
| `topics` | ✓ | string[] | 考察的主题 ID，第一个为主主题 |
| `type` | ✓ | enum | `concept` 概念 / `scenario` 场景分析 / `design` 系统设计 / `coding` 编码 / `project` 项目深挖模板 |
| `difficulty` | ✓ | 1–5 | 1 入门 · 3 中级岗位标准 · 5 资深/专家 |
| `roles` | | string[] | 适用岗位 ID，空数组表示通用 |
| `exercise` | | string | 可选，`coding` 题关联的实验 ID（须已在 `exercises/` 中存在） |
| `interview_weight` | ✓ | high/medium/low | 高频程度 |
| `time_min` | | int | 建议作答时长（分钟） |
| `sources` | | object[] | 题目或答案要点的出处 |
| `status` | ✓ | enum | draft / reviewed / deprecated |
| `updated` | ✓ | date | |

**正文必备章节**：
1. `## 题目` — 面试官原话（面试模式下只展示这一节）
2. `## 考察意图` — 想考什么能力
3. `## 参考答案要点` — 分点列出，供学习模式展示和评分参考
4. `## 评分 Rubric` — 表格 `| # | 要点 | 权重 |`，**权重合计为 10**
5. `## 追问链` — 至少 2 条，按深入程度排序；高频核心题与新增题推荐采用三段式锚点（`**追问**` / `**深水区踩分点**` / `**伪回答警示**`）
6. `## 常见错误 / 减分项` — 至少 1 条

---

## 3. 实验 Exercise — `exercises/<domain>/<slug>/`

```text
<slug>/
├── README.md        # frontmatter + 目标、步骤、验收标准
├── starter/         # 起始代码（用户在 learner/workspace/ 中的副本里作答）
├── tests/           # 自动化测试，Agent 运行以判定完成度
└── solution/        # 可选，参考实现（除非用户要求，不直接展示）
```

README frontmatter：`id`（`ex.<domain>.<slug>`）、`title`、`topics`、`difficulty`（1–5）、`time_min`、`language`（如 python）、`run`（运行测试的命令）、`status`、`updated`。

---

## 4. 课程结构 — `curriculum/`

### 4.1 `taxonomy.yaml`
```yaml
domains:
  - id: agent
    title: 智能体
    topics:
      - {id: agent.loop, title: Agent 循环, level: L1, volatility: medium}
```
- `volatility`（可选，建议必填）：内容保鲜波动等级，`high`（90 天）/ `medium`（180 天）/ `low`（365 天），供 `lal.py lint --check-stale` 巡检使用。

### 4.2 岗位 `roles/<slug>.yaml`
| 字段 | 说明 |
|---|---|
| `id` / `title` / `description` | |
| `interview_mix` | 题型配比，如 `{concept: 0.4, design: 0.3, project: 0.2, coding: 0.1}`，合计为 1 |
| `requirements` | `[{topic, target: 0–5, weight: high/medium/low}]`，target 按 mid 资历设定（junior −1，senior +0.5） |

### 4.3 路径 `paths/<slug>.yaml`
| 字段 | 说明 |
|---|---|
| `id` / `title` / `for_role` / `estimated_hours` | |
| `stages` | `[{name, goal, topics: [...], checkpoint: {questions: N, pass: 0.6}}]` |

---

## 5. 素材 Source — `sources/*.yaml`

通用素材登记在 `sources/registry.yaml`。按领域新增的素材可以放在 `sources/<domain>.yaml`，格式同样是顶层 `sources:` 列表。所有文件中的 ID 必须全局唯一。

| 字段 | 必填 | 说明 |
|---|---|---|
| `id` | ✓ | `src.<slug>` |
| `title` | ✓ | |
| `url` | ✓ | |
| `type` | ✓ | github-repo / article / paper / doc / course / video |
| `lang` | ✓ | zh / en |
| `license` | ✓ | SPDX ID；没有许可证写 `none`，未知写 `NOASSERTION` |
| `reuse` | ✓ | `adapt` / `link-only`（规则见 ARCHITECTURE §8.1） |
| `trust` | ✓ | A / B / C |
| `topics` | | 覆盖的主题 ID 或领域通配，如 `agent.*` |
| `status` | ✓ | candidate / ingested / stale / rejected |
| `pinned_ref` | | 收录时的 commit SHA |
| `ingested_at` | | 收录日期 |
| `notes` | | 备注 |

---

## 6. 学习者状态 — `learner/`（本地私有，不入库）

| 文件 | 格式 | 角色 | 谁来写 | 说明 |
|---|---|---|---|---|
| `profile.yaml` | YAML | 输入 | Agent（建档时）/ 用户 | 见 `templates/learner/profile.yaml` |
| `events.jsonl` | JSONL | **事实来源** | `lal.py record` | 每次作答一行，只追加。字段：`ts, mode, session, question_id, topics, difficulty, score, dims?, hinted?, stage?, title?, misconceptions?` |
| `mastery.json` | JSON | 派生 | `lal.py record / rebuild` | `{"topics": {<topic-id>: {score, last_seen, evidence_count, primary_count}}}` |
| `review-queue.json` | JSON | 派生 | `lal.py record / rebuild` | `{"items": {<question-id>: {ease, reps, interval, due, last, last_score}}}` |
| `mistakes.md` | Markdown | 派生 | `lal.py record`（得分 < 0.6 时） | 错题本 |
| `sessions/*.md` | Markdown | 记录 | Agent | 会话记录与面试报告 |
| `workspace/` | 目录 | 工作区 | 用户 | 实验作答副本 |

**派生文件不要手工修改**：它们随时可以用 `python3 tools/lal.py rebuild` 从 `events.jsonl` 重新计算。计算规则见 ARCHITECTURE §9。
