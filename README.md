<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-zh-dark.svg">
  <img alt="learn-agent-with-ai：和 AI 一起学 AI" src="docs/assets/banner-zh-light.svg" width="100%">
</picture>

**简体中文** · [English](README.en.md)

[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-3776ab?style=flat-square&logo=python&logoColor=white)](#快速开始)
[![Dependencies: none](https://img.shields.io/badge/dependencies-none-2da44e?style=flat-square)](tools/lal.py)
[![Code: MIT](https://img.shields.io/badge/code-MIT-6e56cf?style=flat-square)](LICENSE)
[![Content: CC BY-SA 4.0](https://img.shields.io/badge/content-CC%20BY--SA%204.0-6e56cf?style=flat-square)](LICENSE-CONTENT.md)

[快速开始](#快速开始) · [怎么运作](#怎么运作) · [动手实验](#动手实验) · [内容](#内容) · [参与贡献](CONTRIBUTING.md)

</div>

<br>

一个在 Coding Agent 里运行的 AI 工程学习仓库。克隆下来，在 Claude Code 里输入 `/learn`，它就成了你的导师：对照目标岗位找差距，按工程手册分块讲解，让你在本地写代码、修故障，用独立的评分员做模拟面试，再按遗忘曲线安排复习。

不需要数据库，不需要 API Key，也不需要安装任何依赖。

## 为什么不直接问大模型

| 直接和大模型聊 | 在这个仓库里学 |
|---|---|
| 想到哪问到哪，没有岗位基线，下次也不记得你学过什么 | 4 个岗位能力模型和 30 天路径；每次作答写入本地事件流，掌握度和复习排期由脚本确定性计算 |
| 面试追问停在表面，长篇套话也能拿高分 | 面试官只提问、不打分；独立上下文的评分员按 rubric 和追问判分点打分，专门校准过“背答案”和“堆术语” |
| 只能聊概念，没有可以动手的环境 | 16 个零依赖实验：11 个从零实现核心机制，5 个修复带隐患的线上系统，全部自动验收 |

## 快速开始

只需要 Python 3.9+（macOS 和大多数 Linux 自带）和一个 Coding Agent。

```bash
git clone https://github.com/Transcendo/learn-agent-with-ai.git
cd learn-agent-with-ai
claude
```

然后输入命令：

| 命令 | 作用 |
|---|---|
| `/learn` | 继续学习路径中的下一个主题。第一次使用会先建档，可选做 5 题入学测评 |
| `/learn agent.harness` | 学指定主题，也可以用关键词，如 `/learn Prompt Cache` |
| `/interview` | 按目标岗位来一场 45–60 分钟的混合模拟面试 |
| `/interview type=coding focus=agent` | 专练编码与线上排障 |
| `/interview type=design` | 专练带定量估算的系统设计 |
| `/recall` | 复习今天到期的题目和错题 |
| `/progress` | 查看岗位就绪度、薄弱主题，以及离面试日每天需要投入多少时间 |

Codex、Cursor、Gemini CLI 用户直接用自然语言说“开始学习”或“来一场模拟面试”，它们会读取 [AGENTS.md](AGENTS.md)。想用英文学，直接用英文和它说话即可。

<details>
<summary>可选：每次打开会话时自动显示学习状态</summary>

<br>

在本地的 `.claude/settings.local.json`（已被 `.gitignore` 忽略）中加入：

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "python3 tools/lal.py status" } ] }
    ]
  }
}
```

</details>

## 怎么运作

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/assets/loop-zh-dark.svg">
  <img alt="诊断 → 学习 → 动手 → 面试 → 复习，薄弱点和到期题回流到学习；底层是内容目录和 lal.py 状态引擎" src="docs/assets/loop-zh-light.svg" width="100%">
</picture>

- **剧本驱动**：每种模式的步骤写在 [`playbooks/`](playbooks) 里，入口是 [`AGENTS.md`](AGENTS.md)，不绑定某一个 Agent。
- **状态交给脚本**：[`tools/lal.py`](tools/lal.py) 负责记录作答、计算掌握度、选题防泄题、排复习。Agent 不手算任何分数。
- **评分隔离**：面试官和评分员是两个上下文。评分员只看到题目和你的回答，看不到面试过程中的寒暄和提示。
- **数据留在本地**：学习档案、作答记录和简历都在 `learner/`，已被 `.gitignore` 排除，不会被提交。

一场编码面试大致是这样：

```text
> /interview type=coding focus=infra

[选题]
  q.infra.0016 · coding · 难度 3 · 修复多轮 Agent 会话的 Prompt Cache 抖动

[面试官]
  故障现场已复制到 learner/workspace/ex.infra.debug-cache-thrashing/。
  先运行 demo.py 复现：12 轮命中率 0%，第 12 轮 TTFT 1225 ms，费用接近原来的 5 倍。
  在不丢语义信息的前提下找到并修掉 3 处根因，让 16 个验收测试通过。

  …… 你在本地读 incident_log.txt，逐处修复，测试 16/16 通过，命中率 0% → 87% ……

[追问]
  为什么只修第一处时命中率只到 16.5%，三处全修却到 87%？
  上下文满了需要压缩时，怎样避免每次压缩都把缓存打穿？

[评分]
  独立的 grader 子代理按 rubric 与追问判分点打分，lal.py 写入事件流与复习队列
```

## 四个岗位

| 岗位 | 侧重 |
|---|---|
| [Agent 工程师](curriculum/paths/agent-engineer-30d.yaml) | 工具调用、规划、记忆、MCP、Harness、多智能体、安全 |
| [大模型应用工程师](curriculum/paths/llm-app-engineer-30d.yaml) | 提示词与上下文工程、RAG、结构化输出、评测 |
| [大模型算法工程师](curriculum/paths/llm-algo-engineer-30d.yaml) | Transformer、预训练、SFT、PEFT、对齐、推理模型 |
| [AI Infra 工程师](curriculum/paths/ai-infra-engineer-30d.yaml) | 推理优化、KV Cache、推理服务、量化、成本与延迟 |

点击岗位查看对应的 30 天路径：分 4 周，每周结束有一次面试式检查点。已经会的主题，告诉导师“我已经会了”，答对一道验证题就可以跳过。

## 动手实验

16 个实验只用 Python 标准库，用确定性的 `ScriptedLLM` 和离线数据代替真实模型，不需要 API Key。每个实验都有自动化测试（共 339 个），CI 会确认参考答案能通过、起始代码不能通过。完整清单见 [`exercises/`](exercises/README.md)。

**线上排障**：每个沙盒的正常路径都能跑通，但藏着 3 处会在线上出事的隐患，配有事故日志。

| 线上事故 | 修复前 → 修复后 |
|---|---|
| `ex.agent.debug-runaway-loop`<br>异常被静默吞掉、同参数调用死循环烧预算、超大工具输出挤掉系统提示 | 12/16 失败 → 16/16 通过 |
| `ex.agent.debug-confused-deputy`<br>两个 MCP Server 同名工具互相覆盖、工具描述被投毒、跨服务泄露密钥 | 12/15 失败 → 15/15 通过 |
| `ex.rag.debug-recall-collapse`<br>固定窗口切断表格和代码块、RRF 名次偏移且分数被覆盖、多轮改写丢失原实体 | Recall@5 0.42 → 1.00 |
| `ex.eval.debug-inflated-judge`<br>评委有位置偏差、偏爱长回答、few-shot 示例泄露进评测集 | 胜率 87.5%（放行）→ 37.5%（拦截） |
| `ex.infra.debug-cache-thrashing`<br>系统提示顶部带实时时间戳、工具列表按调用次数重排、检索片段插在历史之前 | 缓存命中率 0% → 87%，成本降 78% |

<details>
<summary><b>从零实现</b>：11 个核心机制</summary>

<br>

| 实验 | 你要实现的 |
|---|---|
| `ex.agent.mini-loop` | 最小 Agent 循环：工具调用、并行执行、错误回填、步数上限 |
| `ex.agent.mini-tool-server` | MCP 风格的 JSON-RPC 2.0 工具服务器：发现、参数校验、协议错误与工具错误分离 |
| `ex.agent.mini-harness` | Coding Agent 的 harness：按行号读文件、唯一匹配编辑、`deny / ask / allow` 权限钩子、不拆散工具调用对的历史压缩 |
| `ex.agent.subagent-handoff` | 主从 Agent 的上下文隔离派发：只读权限、有界 JSON 摘要回传、上下文污染率对比 |
| `ex.rag.naive-to-hybrid` | BM25、稠密检索与 RRF 融合，用 Recall@k 对比三种方案 |
| `ex.rag.agentic-multihop` | 多跳检索：子查询拆解、证据充分即停、重复查询熔断、证据不足时拒答 |
| `ex.prompt.injection-defense` | 邮件助手的三层防注入：分隔符、工具与域名策略、污点追踪，输出 7×5 攻防矩阵 |
| `ex.prompt.schema-repair-loop` | 严格的 JSON Schema 校验（注意 `bool` 不是 `int`）、失败分类与定向修复循环 |
| `ex.eval.judge-agreement` | 评委与人工的一致率、Cohen's kappa、位置偏差量化与交换顺序去偏 |
| `ex.eval.trajectory-grader` | Agent 轨迹评测：终态断言、工具调用顺序约束、来回震荡检测、无偏的 `pass@k` 与 `pass^k` |
| `ex.llm.kv-cache-budget` | MHA / GQA 的 KV Cache 显存、张量并行下的并发上限、Prefill / Decode 延迟估算、Prompt Cache 成本 |

</details>

## 内容

| 领域 | 知识点 | 题目 | 实验 |
|---|---:|---:|---:|
| **Agent**<br><sub>循环 · 工具调用 · 规划 · 记忆 · MCP · Skills · 多智能体 · Harness · 安全</sub> | 14 | 40 | 6 |
| **RAG**<br><sub>切分 · 混合检索 · 重排 · 查询改写 · 评测 · Agentic RAG · GraphRAG</sub> | 8 | 23 | 3 |
| **提示词与上下文工程**<br><sub>思维链 · 结构化输出 · 上下文工程 · 注入防御</sub> | 5 | 14 | 2 |
| **大模型**<br><sub>分词 · 解码 · 架构 · 预训练 · SFT · PEFT · 对齐 · 推理模型 · 长上下文 · 推理优化</sub> | 11 | 33 | 1 |
| **基础**<br><sub>机器学习 · 神经网络 · Embedding · 注意力 · Transformer</sub> | 5 | 14 | — |
| **评测**<br><sub>LLM 评测 · LLM-as-a-Judge · Agent 评测 · 基准</sub> | 4 | 12 | 3 |
| **工程化**<br><sub>可观测性 · 成本与延迟 · 护栏 · 推理服务 · 量化</sub> | 5 | 15 | 1 |
| **系统设计**<br><sub>方法论 · Coding Agent · Deep Research · 企业 RAG · 客服 Agent</sub> | 5 | 18 | — |
| **面试技能**<br><sub>自我介绍 · 项目深挖</sub> | 2 | 6 | — |
| **合计** | **59** | **175** | **16** |

- **知识点**按固定结构写成：TL;DR、原理、变体、工程权衡、常见误区、面试视角、动手、参考来源。其中 36 篇主干主题附有“新手写法 vs 生产写法”的代码对照和关键数量级。
- **题目**都带 10 分制 rubric、追问链和常见错误。题型分布：概念 71、场景 67、系统设计 18、编码 13、项目深挖 6。91 道高频题的追问写到了“判分点”和“如何识别背出来的答案”。

## 内容是怎么来的

- **AI 撰写，AI 审阅**：内容由 Claude 等前沿模型撰写，再由独立上下文的 AI 审阅子代理对照官方文档、论文等可追溯的一手信源逐篇核查。294 条参考信源登记在 [`sources/`](sources)，并按许可证决定能否改编。
- **每次提交都有 CI**：内容结构与交叉引用校验、16 个实验的参考答案和起始代码双向验证、`lal.py` 单元测试。
- **评分员单独校准**：30 道题、112 条用例，覆盖“背答案后追问露馅”“堆术语没有机制”“口语化但完全正确”三类对抗样本。最近一次盲评 109/112 落在预期区间，同题好、中、差三档的排序没有颠倒。记录见 [`evals/grader/`](evals/grader/README.md)。
- **按变化快慢保鲜**：每个主题按变化速度设 90 / 180 / 365 天的保鲜期，每周自动巡检过期内容和上游信源，有变化就开 issue。

发现错误或过时的内容，欢迎提交 [内容纠错](https://github.com/Transcendo/learn-agent-with-ai/issues/new?template=content-fix.yml)。

## 中文与 English

仓库默认中文，也完整支持英文学习者：

- 建档时用英文和导师对话，之后的讲解、提问、反馈和面试报告都会用英文。随时可以说 “switch to English” 或“用中文”切换。
- 已翻译的内容放在原文旁边，文件名为 `*.en.md`。还没有译文的内容由 Agent 现场翻译，评分始终依据原文 rubric。
- `python3 tools/lal.py i18n` 查看翻译覆盖率和过期译文；`lal.py` 的学习者命令会按档案中的语言输出，也可以加 `--lang en`。

## 维护者

```bash
python3 tools/lal.py lint --check-stale                  # 校验全部内容的结构、交叉引用与保鲜期
python3 tools/lal.py verify-exercises                    # 参考答案必须通过、起始代码必须失败
python3 -m unittest discover -s tools -p "test_*.py"     # lal.py 单元测试
python3 tools/lal.py coverage --todo                     # 按岗位权重排出最需要补的内容
python3 tools/lal.py i18n --missing                      # 还没有英文译文的内容
python3 tools/lal.py calibrate                           # 评分员校准集格式检查
python3 tools/lal.py sync-sources --check                # 巡检外部信源

# 导出静态站数据
python3 tools/lal.py export-site --out site/public/data/catalog.json
```

<details>
<summary>仓库结构</summary>

<br>

```text
curriculum/   主题分类（59 个主题，含保鲜等级）、4 个岗位能力模型、4 条 30 天路径
knowledge/    59 篇知识点
questions/    175 道面试题
exercises/    16 个实验（starter / tests / solution）
evals/        评分员校准集与历次盲评记录
sources/      外部信源登记与许可证策略
playbooks/    各模式的执行剧本，所有 Agent 通用
templates/    内容、译文和学习者档案模板
tools/        lal.py 及其单元测试
.claude/      Claude Code 的命令（skills）与 grader、curator 子代理
learner/      你的本地学习状态（不入库）
docs/         架构设计、内容规范、路线图与 README 素材
```

</details>

设计细节见 [架构设计](docs/ARCHITECTURE.md) 和 [内容规范](docs/CONTENT_SPEC.md)，参与贡献见 [贡献指南](CONTRIBUTING.md)。

## 许可

代码采用 [MIT](LICENSE)，学习内容采用 [CC BY-SA 4.0](LICENSE-CONTENT.md)。
