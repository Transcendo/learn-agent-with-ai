# learn-agent-with-ai 架构设计

> 版本 v1.1 · 2026-11-18
> 相关文档：[内容规范 CONTENT_SPEC.md](CONTENT_SPEC.md) · [Agent 入口 AGENTS.md](../AGENTS.md)

---

## 1. 定位

**一个可以被 AI Agent Harness（Claude Code / Codex / Cursor / Gemini CLI …）"运行"的 AI 学习与面试仓库。**

- 仓库本身**不是一个应用程序**，而是 **内容（知识库、题库、课程结构）+ 协议（各模式的执行剧本）**。
- Harness 是运行时：用户 `clone` 仓库 → 在仓库里启动 Claude Code → 输入 `/learn` 或 `/interview`，Agent 按协议读取内容、与用户对话、记录进度。
- 外部素材（GitHub 仓库、博客、文档、论文）经过 **登记 → 缓存 → 提炼 → 校验** 进入知识库。

### 1.1 目标用户与模式

| 用户 | 主要模式 | 入口 | 做什么 | 产出 |
|---|---|---|---|---|
| 学习者 | **学习模式** Learn | `/learn [主题\|路径]` | 按路径/主题讲解，提问检验，动手实验 | 掌握度更新、复习计划、知识卡片 |
| 求职者 | **面试模式** Interview | `/interview [岗位] [类型]` | 按岗位能力模型模拟面试，追问，独立评分 | 面试报告、错题本、薄弱点 |
| 两者 | 复习 Review | `/recall` | 间隔重复，巩固已学内容 | 复习排期更新 |
| 两者 | 进度 Progress | `/progress` | 对照目标岗位查看差距 | 差距报告、后续计划 |
| 维护者 | 收录 Ingest | `/ingest <url>` | 把外部素材提炼进知识库 | 知识点/题目草稿（PR） |

两种主模式不是孤立的，而是一个**闭环**：

```mermaid
flowchart LR
  I["面试 /interview"] -->|暴露薄弱点| G["差距分析"]
  G -->|推荐主题| L["学习 /learn"]
  L -->|写入复习队列| R["复习 /recall"]
  R -->|巩固后再验证| I
  L -->|发现知识库缺口| C["收录 /ingest"]
  C --> KB[("知识库 + 题库")]
  KB --> L
  KB --> I
```

---

## 2. 设计原则

1. **仓库即程序，与 Harness 无关**：内容与流程全部用 Markdown / YAML 表达，任何能读写文件的 Agent 都能执行。
2. **单一事实来源 + 薄适配层**：核心规则在 `AGENTS.md`，模式流程在 `playbooks/`。`.claude/` 等目录只是入口包装，不重复写逻辑。
3. **提炼而非搬运（Distill, don't copy）**：外部素材登记在 `sources/`，知识库用自己的话重写并标注出处。原文只缓存在本地，不入库（见 §8）。
4. **内容与学习者状态分离**：内容随 `git pull` 升级，`learner/` 只存在于本地，不入库。这样升级内容不会覆盖个人进度，简历等隐私也不会泄露。
5. **确定性的事交给脚本，判断性的事交给模型**：选题、排期、校验、统计用脚本（`tools/lal.py`）。讲解、追问、评分判断交给 LLM。
6. **出题与评分分离**：面试官（主对话）面试过程中不评价。评分由**上下文隔离的 grader 子代理**依据 rubric 完成，避免被对话氛围带偏或手软。
7. **一切可追溯**：每个知识点、题目、实验都有稳定 ID、来源和审核状态。每次作答都以事件形式记录。

---

## 3. 总体架构

```mermaid
flowchart TB
  USER(("用户")) <--> H["Harness<br/>Claude Code / Codex / Cursor ..."]

  subgraph REPO["learn-agent-with-ai 仓库（随 git 分发）"]
    direction TB
    subgraph ADAPT["④ 适配层"]
      AG["AGENTS.md<br/>路由与全局规则"]
      CC[".claude/<br/>skills · agents · settings"]
    end
    subgraph PROTO["③ 协议层"]
      PB["playbooks/<br/>learn · interview · review · progress · ingest · _shared"]
    end
    subgraph CONTENT["② 内容层"]
      CUR["curriculum/<br/>taxonomy · roles · paths"]
      KB["knowledge/<br/>知识点"]
      QB["questions/<br/>题库 + rubric"]
      EX["exercises/<br/>动手实验 + 测试"]
    end
    SRC["① sources/registry.yaml<br/>素材登记"]
    TOOLS["tools/lal.py<br/>record · pick · next · due · progress · lint · coverage"]
  end

  subgraph LOCAL["本地私有（gitignored）"]
    LS["learner/<br/>profile · events · mastery · review-queue · sessions · mistakes"]
    CACHE[".cache/sources/<br/>素材原文缓存"]
  end

  EXT["外部素材<br/>GitHub · 博客 · 文档 · 论文"]

  H --> AG
  H --> CC
  CC --> PB
  AG --> PB
  PB --> CONTENT
  PB <--> LS
  PB -.-> TOOLS
  TOOLS -.-> LS
  EXT -->|"/ingest 拉取"| CACHE
  SRC -.->|登记与许可证| CACHE
  CACHE -->|"提炼 + 引用"| CONTENT
```

| 层 | 职责 | 变化频率 | 谁来改 |
|---|---|---|---|
| ① 素材层 `sources/` | 登记外部素材：URL、许可证、可信度、覆盖主题、收录版本 | 中 | 维护者 / `/ingest` |
| ② 内容层 `curriculum/` `knowledge/` `questions/` `exercises/` | 结构化知识资产，彼此通过 ID 链接 | 高 | 维护者 / 社区 PR |
| ③ 协议层 `playbooks/` | 每种模式的执行剧本（步骤、规则、输出格式） | 低 | 维护者 |
| ④ 适配层 `AGENTS.md` `.claude/` | 把用户意图路由到剧本，并利用各 Harness 的特有能力 | 低 | 维护者 |
| 状态层 `learner/` | 每个用户自己的画像、作答事件、掌握度、复习排期 | 每次使用 | Agent 自动维护 |
| 工具层 `tools/lal.py` | 确定性计算：记录作答、掌握度与排期、选题、路径推进、校验、覆盖率（Python 标准库，零依赖） | 低 | 维护者 |

---

## 4. 目录结构

```text
learn-agent-with-ai/
├── README.md                    # 用户向：是什么、怎么用
├── AGENTS.md                    # Agent 向：全局规则 + 意图路由（所有 Harness 共用）
├── CLAUDE.md                    # Claude Code 专属补充（@AGENTS.md）
│
├── docs/
│   ├── ARCHITECTURE.md          # 本文档
│   └── CONTENT_SPEC.md          # 所有内容实体的字段规范
│
├── curriculum/                  # 课程结构：内容的"骨架"
│   ├── taxonomy.yaml            # 领域 → 主题树（所有主题 ID 的唯一登记处）
│   ├── roles/                   # 岗位能力模型：每个主题的目标掌握度、面试题型配比
│   │   ├── agent-engineer.yaml
│   │   ├── llm-app-engineer.yaml
│   │   ├── llm-algo-engineer.yaml
│   │   └── ai-infra-engineer.yaml
│   └── paths/                   # 学习路径：有序的主题序列 + 阶段检查点（每个岗位一条 30 天路径）
│       └── <role>-30d.yaml
│
├── knowledge/                   # 知识点（每个主题一篇），路径与主题 ID 对应
│   └── <domain>/<topic>.md      # 例：agent.loop → knowledge/agent/loop.md
│
├── questions/                   # 题库（每题一个文件，含参考要点 + 评分 rubric + 追问链）
│   └── <domain>/<nnnn>-<slug>.md
│
├── exercises/                   # 动手实验（起始代码 + 测试，Agent 可运行验证）
│   └── <domain>/<slug>/
│
├── sources/
│   └── registry.yaml            # 外部素材登记表
│
├── playbooks/                   # 模式协议（Harness 无关）
│   ├── _shared.md               # 公共约定：建档、主题解析、状态更新公式、文件格式
│   ├── learn.md
│   ├── interview.md
│   ├── review.md
│   ├── progress.md
│   └── ingest.md
│
├── .claude/                     # Claude Code 适配
│   ├── settings.json            # （可选，由用户自行添加）预授权 git clone / WebFetch 等，减少确认弹窗
│   ├── skills/<mode>/SKILL.md   # /learn /interview /recall /progress /ingest
│   └── agents/
│       ├── grader.md            # 独立评分子代理
│       └── curator.md           # 素材提炼子代理
│
├── templates/                   # 新建内容 / 学习者档案的模板
├── tools/lal.py                 # 确定性计算 CLI（Python 3.9+ 标准库，零依赖）
├── evals/grader/                # 评分员校准用例与历次校准结果（流程见 playbooks/calibrate.md）
│
├── learner/                     # 【gitignored】个人状态，首次使用时由模板生成
└── .cache/                      # 【gitignored】素材原文缓存
```

---

## 5. 数据模型

完整字段见 [CONTENT_SPEC.md](CONTENT_SPEC.md)，这里说明实体之间的关系和关键设计。

### 5.1 实体关系

```mermaid
erDiagram
  TAXONOMY ||--|{ TOPIC : "登记"
  TOPIC ||--o| NOTE : "1:1 知识点"
  TOPIC }o--o{ TOPIC : "prerequisites"
  QUESTION }|--|{ TOPIC : "考察"
  EXERCISE }|--|{ TOPIC : "练习"
  ROLE ||--|{ REQUIREMENT : "能力要求"
  REQUIREMENT }o--|| TOPIC : "目标掌握度"
  PATH ||--|{ STAGE : "阶段"
  STAGE }o--|{ TOPIC : "包含"
  NOTE }o--o{ SOURCE : "引用"
  QUESTION }o--o{ SOURCE : "引用"
  EVENT }o--|| QUESTION : "作答"
  EVENT }o--|{ TOPIC : "影响掌握度"
```

### 5.2 ID 规范

| 实体 | 格式 | 示例 | 文件位置 |
|---|---|---|---|
| 主题 / 知识点 | `<domain>.<topic>` | `agent.loop` | `knowledge/agent/loop.md` |
| 题目 | `q.<domain>.<nnnn>` | `q.agent.0001` | `questions/agent/0001-agent-loop.md` |
| 实验 | `ex.<domain>.<slug>` | `ex.agent.mini-loop` | `exercises/agent/mini-loop/` |
| 岗位 | `role.<slug>` | `role.agent-engineer` | `curriculum/roles/agent-engineer.yaml` |
| 路径 | `path.<slug>` | `path.agent-engineer-30d` | `curriculum/paths/agent-engineer-30d.yaml` |
| 素材 | `src.<slug>` | `src.hello-agents` | `sources/registry.yaml` 中的条目 |

- ID 一经发布**不再修改**（学习者事件日志依赖它）。需要重命名时，在 frontmatter 中保留 `aliases`。
- 所有主题 ID 必须先在 `curriculum/taxonomy.yaml` 登记，其它地方只能引用已登记的 ID（由 lint 保证）。

### 5.3 内容实体要点

- **知识点 Note**：frontmatter（id、level、prerequisites、sources、status）+ 固定章节（TL;DR、原理、工程权衡、常见误区、面试视角、参考来源）。"面试视角"章节链接到题目，使学习和面试共用同一套知识。
- **题目 Question**：包含 `type`（concept / design / scenario / coding / project）、`difficulty` 1–5、适用岗位、**参考答案要点、评分 rubric（带权重）、追问链、常见错误**。rubric 是面试评分的唯一依据。
- **实验 Exercise**：`README.md`（目标与步骤）+ `starter/` + `tests/`，可选 `solution/`。Agent 运行测试即可客观判断完成度。
- **岗位 Role**：能力模型，即每个主题的目标掌握度（0–5）和权重，加上面试题型配比。它同时驱动面试选题和差距分析。
- **路径 Path**：有序阶段，每个阶段包含若干主题和一个检查点（N 道题，通过线）。

### 5.4 学习者状态（`learner/`，本地私有）

```text
learner/
├── profile.yaml        # 画像：目标岗位、资历、面试日期、背景、简历项目（项目深挖用）、偏好
├── events.jsonl        # 【事实来源】每次作答一行，只追加
├── mastery.json        # 【派生】主题掌握度 0–5
├── review-queue.json   # 【派生】题目级间隔重复排期
├── mistakes.md         # 错题本（人类可读）
└── sessions/           # 每次学习/面试的记录与报告
```

采用**事件溯源**：`events.jsonl` 是唯一事实来源，`mastery.json` 和 `review-queue.json` 都可以由事件重新计算。以后调整算法时，只要重放事件就能得到新结果，不会丢失历史。
- Agent 只调用 `python3 tools/lal.py record …` 追加事件；脚本负责重算派生文件和错题本。
- 调整算法后运行 `python3 tools/lal.py rebuild`，即可从全部历史事件重新计算。

---

## 6. 模式设计

### 6.1 学习模式 `/learn`

```mermaid
flowchart TD
  A["lal.py status<br/>未建档则建档 + 可选入学测评"] --> B{"参数"}
  B -->|"空 / 路径 ID"| B1["lal.py next<br/>下一个未达标、未跳过的主题"]
  B -->|"主题 / 关键词"| B2["lal.py find"]
  B1 -->|阶段主题全部达标| CP["阶段检查点<br/>grader 评分，不通过则回炉"]
  B1 --> K{"有知识点？"}
  B2 --> K
  K -->|否| KG["缺口选项：外部素材【KB 外】<br/>/ 换有知识点的主题 / 标记已会"]
  K -->|是| C["前置检查<br/>未记录的前置合并问一次"]
  KG --> C
  C --> D["开放式诊断<br/>（不用题库题）"]
  D --> E["分块讲解<br/>按偏好：讲解 / 苏格拉底 / 费曼"]
  E --> F["检验 2–3 题<br/>lal.py pick 取题，不足则先写 rubric 再临时出题"]
  F --> G{"有对应实验？"}
  G -->|是| H["引导动手，运行测试"]
  G -->|否| I
  H --> I["收尾：知识卡片<br/>lal.py record 记录每题"]
  I --> J["lal.py next 推荐下一步"]
```

要点：
- **以知识库为骨架**，讲解内容来自 `knowledge/`。需要原文细节时，在用户同意后从 `.cache/sources/` 或网络读取，并注明来源。
- **知识库缺口处理**：主题没有知识点时，给用户三个选项：用外部素材学（标注【KB 外】）、先学路径中下一个有知识点的主题、或标记为已会。缺口记入 `learner/kb-gaps.md`，维护者可以用 `/ingest --plan` 汇总补齐。这样学习过程会持续产出内容需求。
- **题库保护**：诊断不用题库题；检验和面试都通过 `lal.py pick` 选题，7 天内任何模式下做过的题都不会再出，避免学习模式“泄题”给面试模式。
- **临时题先写 rubric**：题库不够时可以临时出题，但必须在提问之前写好 rubric 并落盘，评分时它和题库 rubric 一样是唯一依据。
- 学习模式下评分是**轻量的即时反馈**，由主对话按 rubric 自评。阶段检查点和面试则使用独立的 grader。

### 6.2 面试模式 `/interview`

参数（均可选，缺省值取自 profile）：`role`、`type`（mixed / concept / design / project / coding）、`focus`（领域或主题）、`length`（题数或分钟）、`style`（friendly / standard / stress）。

```mermaid
sequenceDiagram
  participant U as 候选人
  participant M as 面试官（主对话）
  participant S as 选题（规则 / tools pick）
  participant G as grader 子代理
  participant L as learner/
  M->>L: 读 profile / mastery / 近期面试记录
  M->>S: 岗位能力模型 + 薄弱点 + 题型配比
  S-->>M: 题单（N 题，难度自适应起点）
  loop 每道题
    M->>U: 提问
    U->>M: 回答
    M->>U: 追问（≤3 轮，不评价对错）
    Note over M: 原样记录回答；按表现调整下一题难度
  end
  M->>G: 题目 ID + 回答原文（逐题，可并行）
  G-->>M: JSON：rubric 命中、维度分、误区、遗漏点
  M->>L: 追加 events · 更新 mastery / review-queue · 写错题本与 session 报告
  M->>U: 面试报告 + 薄弱点 → /learn 建议
```

**选题策略**（由 `python3 tools/lal.py pick` 计算，题库不足时返回需要临时出题的主题）：

```text
priority(q) = 3 · gap(q.topic)            # gap = max(0, 岗位目标掌握度 − 当前掌握度)
            + 1 · interview_weight(q)       # 高频考点 high=2 / medium=1 / low=0
            + 1 · [14 天内未被问过]
            − 2 · [7 天内已被问过]
约束：题型比例符合 role.interview_mix；难度从 估计水平 ± 1 起步，
      答得好就 +1，答得差就 −1 或换相邻主题（类似自适应测验）。
```

**面试类型**：
| 类型 | 内容 | 题目来源 |
|---|---|---|
| concept 八股 | 原理与概念 | `questions/`（type=concept/scenario） |
| design 系统设计 | AI 系统设计（RAG 平台、客服 Agent、Coding Agent…） | `questions/`（type=design）+ `sysdesign.*` 知识点 |
| project 项目深挖 | 围绕用户简历项目连环追问 | `profile.resume_projects` + 题目模板 `career.project-deep-dive` |
| coding 编码 | 限时实现（如最小 Agent 循环、Attention） | `exercises/`，运行测试判定 |

**报告**包含：总分与等级、四维度（准确性 / 深度 / 表达结构 / 工程权衡）、逐题 rubric 命中情况、最需要补的 3 个主题（附 `/learn` 链接）、和上次面试的对比。

### 6.3 复习模式 `/recall`

用 `lal.py due` 取 `due <= 今天` 的题目快问快答，即时评分并更新 SM-2 排期，然后汇报“今日复习 N 题，正确率 X，下次复习时间”。

### 6.4 收录模式 `/ingest`（维护者）

```mermaid
flowchart LR
  A["登记<br/>registry.yaml"] --> B["拉取<br/>.cache/sources/&lt;id&gt;"]
  B --> C{"许可证闸门"}
  C -->|宽松许可| D1["可改编 + 署名"]
  C -->|未声明 / 限制性| D2["只写摘要 + 链接"]
  D1 --> E["curator 子代理<br/>映射到 taxonomy<br/>产出新增/更新计划"]
  D2 --> E
  E --> F["提炼并核对信源<br/>status: reviewed"]
  F --> G["校验<br/>schema · ID · 链接 · 题目去重"]
  G --> H["人工审阅 diff → PR"]
```

`/ingest --sync`：对已收录素材，比较 `pinned_ref` 和上游最新提交，列出受影响的知识点，便于跟进更新。

---

## 7. Harness 适配

| Harness | 读取的入口 | 模式触发方式 | 特有能力利用 |
|---|---|---|---|
| **Claude Code**（首要） | `CLAUDE.md` → `@AGENTS.md` | `/learn` 等 skills；也支持自然语言 | grader / curator 子代理；可选 SessionStart hook 运行 `lal.py status` |
| Codex CLI | `AGENTS.md` | 自然语言（“开始学习 RAG”“来一场模拟面试”） | — |
| Cursor | `AGENTS.md` | 自然语言 | — |
| Gemini CLI | 将 `contextFileName` 配置为 `AGENTS.md` | 自然语言 | — |
| Claude Desktop / claude.ai | P2：MCP Server | MCP 工具 | 无需本地文件系统 |

**适配原则**：Skill 文件只写一句“读取并执行 `playbooks/<mode>.md`”。逻辑只在 playbook 中维护，避免多份副本不一致。

**为什么面试官不做子代理**：面试需要多轮实时交互，而子代理运行期间无法和用户对话，所以面试在主对话中进行。评分不需要交互，并且要求上下文隔离，正好适合交给子代理。

---

## 8. 知识来源策略

### 8.1 许可证闸门

| 素材许可 | `reuse` 策略 | 允许的做法 |
|---|---|---|
| MIT / Apache-2.0 / CC0 / CC-BY / CC-BY-SA | `adapt` | 可改编，必须署名并链接；大段改编时保留许可声明（CC-BY-SA 需同协议共享） |
| 未声明 / NOASSERTION / NC / ND / 版权博客 | `link-only` | 只用自己的话总结，短引用（< 2 句），附链接；**不复制题目答案和代码** |

> 面试题仓库的价值主要是**高频考点的信号**：哪些问题常被问到、怎么问。题目本身是通用问题，我们据此自行编写参考要点和 rubric。

### 8.2 可信度分级

- **A** 官方文档、原始论文、模型厂商工程博客
- **B** 知名课程与教程（Microsoft、Hugging Face、Datawhale 等）
- **C** 社区笔记与面经

知识点的核心论断至少要有一个 A 或 B 级来源。只来自 C 级的内容标记为 `status: draft`，等待审核。

### 8.3 首批候选素材

已在 `sources/registry.yaml` 中登记（`status: candidate`）。2026-11-16 通过 GitHub API 核实了存在性和许可证，包括：Datawhale hello-agents / happy-llm、Microsoft ai-agents-for-beginners / generative-ai-for-beginners、Hugging Face agents-course、mlabonne/llm-course、rasbt/LLMs-from-scratch、NirDiamant RAG_Techniques / GenAI_Agents、llm_interview_note 等面试笔记仓库，以及 Anthropic / OpenAI cookbook、MCP 规范、经典论文与博客。

---

## 9. 掌握度与间隔重复

**单题得分**：grader 对每个 rubric 要点判定 命中=1 / 部分=0.5 / 未命中=0，然后
`s = Σ(权重 × 判定) / Σ权重 ∈ [0, 1]`。出现严重误区时 `s` 上限为 0.5。

以下规则的唯一实现是 `tools/lal.py` 中的 `compute_state()`。Agent 只调用 `lal.py record` 追加事件，不手工计算。

**主题掌握度 m ∈ [0, 5]**（指数滑动平均，难度加权）。一道题的 `topics` 中，第一个是主主题，其余是次主题：
```text
evidence = 5 · s · min(1, (difficulty + 1) / 4)    # 难度 1→0.5，2→0.75，≥3→1.0（简单题无法证明高掌握度）

主主题，首次直接考察：  m = min(4, evidence)          # 以该次为准；满分需要重复验证
主主题，之后：          m = 0.6 · m + 0.4 · evidence
次主题，首次：          m = 0.5 · min(4, evidence)
次主题，之后：          m = 0.8 · m + 0.2 · evidence   # 顺带考察的权重减半
```
**遗忘衰减**（只影响展示和选题，不改变存储值）：超过 30 天未接触的主题，有效掌握度为 `m × 0.9^((天数 − 30) / 30)`。

**题目复习排期**：简化 SM-2，`q = round(5s)`：
```text
q < 3 :  reps = 0, interval = 1
q ≥ 3 :  reps += 1; interval = 1（reps=1）| 3（reps=2）| round(interval × ease)
ease   = max(1.3, ease + 0.1 − (5 − q) · (0.08 + (5 − q) · 0.02))   # 初始 2.5
due    = today + interval
同一天重复作答同一题（如学完即被面试问到）：只有 q < 3 才更新排期，避免间隔被重复拉长。
临时题（question_id = adhoc）只计入掌握度，不进入复习队列。
```

---

## 10. 质量保障

- **Schema 校验**（`python3 tools/lal.py lint`，CI 每次提交运行）：frontmatter 必填字段、ID 唯一且已在 taxonomy 登记、文件路径与 ID 对应、prerequisites 和关联题目可解析、rubric 权重合计为 10、追问链 ≥ 2 条、`sources` 引用存在于 registry、`reuse: adapt` 只用于宽松许可证。
- **覆盖率**（`python3 tools/lal.py coverage --todo`）：按岗位权重和路径阶段排出内容建设优先级，作为维护者的待办清单。
- **评分员校准**（`evals/grader/`，30 题 112 条用例）：每道题配好 / 中 / 差三份示例回答和预期得分区间，外加追问露馅、黑话堆砌、实战大白话三类对抗用例；修改 `grader.md`、rubric 或更换模型后重新盲评。CI 只校验用例格式和历史结果文件，真正的重新评分需要在 Agent 中运行（见 `playbooks/calibrate.md`）。这本身也是 `eval.llm-as-judge` 主题的实践案例。
- **准入与勘误（AI 审阅）**：内容由 Claude 等前沿模型撰写，再由**独立上下文的 AI 审阅子代理**对照 A/B 级信源逐篇做事实核查；审阅通过、`lal.py lint` 0 错误、实验 `verify-exercises` 验证通过的内容发布为 `status: reviewed`；仅含 C 级来源、尚未完成 AI 审阅的内容标记 `draft`。上线后通过社区 `content-fix` Issue 与周期性保鲜审计持续勘误。
- **题目去重**：收录时比对同主题题目的标题和考察点，相似题合并为追问或变体。
- **难度校准**（P2）：基于匿名汇总的作答统计（需用户自愿上报）修正 `difficulty`。

---

## 11. 演进路线

| 阶段 | 范围 | 状态 |
|---|---|---|
| **P0 骨架** | 目录结构、内容规范、全部 playbook、Claude Code 适配（skills + 子代理）、taxonomy / 2 个岗位 / 2 条路径、素材登记、样例知识点 2 篇与题目 1 道 | ✅ 完成 |
| **P0.5 工具与协议加固** | `tools/lal.py`（零依赖：record / next / pick / due / progress / skip / lint / coverage）；根据模拟用户演练修正流程：建档完成标记与入学测评、阶段检查点、知识库缺口三选项、临时题先写 rubric、题库防泄题、答案即时落盘、`/review` 改名 `/recall` 以避开 Claude Code 内置命令 | ✅ 完成 |
| **P1 最小可用版** | 两条 30 天路径和两个岗位要求的全部主题，以及它们引用的前置主题：45 个知识点、112 道题（含 10 道设计题、3 道通用项目深挖题）、174 条已核实的素材（按领域拆分为 `sources/*.yaml`）、2 个可自动验证的实验；`tools/test_lal.py` 单元测试；CI 运行单元测试、lint 和 `verify-exercises`；MIT（代码）+ CC BY-SA 4.0（内容）许可；贡献指南与缺口反馈 issue 模板 | ✅ 完成（内容均为 draft） |
| **P1.5 质量** | 4 个子代理分领域事实核查并修正全部内容；评分员校准集（12 道题 40 条用例，含篇幅干扰用例）与首次校准（40/40 落在预期区间，见 `evals/grader/README.md`）；模拟学习者在真实内容上走查全部模式并修复 17 个问题（入学测评不进复习队列、目标 ≥ 3 需两次直接考察才算达标、进度报告给出时间预估、`lal.py topic`、选题按时长与难度过滤等）；SessionStart hook 配置写入 README（由用户自行启用） | ✅ 完成 |
| **P1.6 扩展主题** | taxonomy 中其余 14 个主题全部补齐（59/59）；新增大模型算法工程师、AI Infra 工程师两个岗位及 30 天路径；新增 3 个实验（MCP 风格工具服务器、注入防御、评委一致性）；共 156 道题、294 条素材、5 个实验 | ✅ 完成 |
| **P1.7 自动化发布与社区勘误**（已由 v2.0 吸收） | 跳过阻塞发布的人工逐篇精审，全量完成去 `draft` 化；以 CI 强校验 + 评分员对抗回归 + 社区 Issue 纠错飞轮替代 | ✅ 已归档（并入 v2.0） |
| **v2.0 Core-First 内核升级** | 16 个纯标准库实验（手撕机制 + 生产故障排障双轨）、13 道实战 `coding` 题与 18 道定量 `design` 题、高频核心题三段式深水区追问锚点、36 篇主航道反模式工程手册、信源保鲜与 30 题 100+ 用例盲评校准、`lal.py export-site` 静态站数据底座 | ✅ 完成（v2.0.0） |
| **v2.1 双语与门面** | 中英双语支持（默认中文）：taxonomy / 岗位 / 路径英文标题、学习者命令按 `language` 输出、同目录 `*.en.md` 译文 + `source_digest` 过期检测（`lal.py i18n`）；中英 README 与视觉素材重做；工程修复（实验起始代码必须真正跑到测试、巡检失败不再静默） | ✅ 完成（内容译文按需补齐） |
| **P2 静态文档站与生态演进** | 基于 `catalog.json` 的克制专业静态课程预览站（GitHub Pages，中英切换）、全量英文译文、难度校准、语义检索（内容规模 > 1000 篇时） | 规划中 |

---

## 12. 待决策问题

1. **内容语言**：当前假设以中文为主（素材中英混合，提炼时统一为中文，术语保留英文）。是否需要双语？
2. **领域范围**：当前以“LLM 应用 + Agent 工程”为主线，算法（预训练、对齐数学）和 Infra 作为次要领域。是否需要把算法岗作为一等公民？
3. **仓库许可证**：已按建议默认采用 MIT（代码）+ CC BY-SA 4.0（内容），见 `LICENSE` 与 `LICENSE-CONTENT.md`。仓库所有者如需更改，应在广泛传播前调整。
4. **学习者状态**：默认 gitignore。是否需要支持“私有 fork 中提交 `learner/`，实现多设备同步”？（只需改 `.gitignore`，不影响架构）
5. ~~**工具语言**~~：已定为 Python 3.9+ 标准库、零依赖（`tools/lal.py`），学习者 clone 后无需安装任何东西。
