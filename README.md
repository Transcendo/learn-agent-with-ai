# learn-agent-with-ai

**和 AI 一起学 AI。** 一个可以直接在 Claude Code 等 AI Agent 工具中“运行”的 AI / LLM / Agent 学习与面试仓库。

- **学习模式**：按学习路径或主题讲解，提问检验，动手实验，自动记录掌握度并安排复习。
- **面试模式**：按目标岗位模拟技术面试（概念、系统设计、项目深挖、编码），结束后独立评分，生成面试报告，指出薄弱点。

两种模式形成闭环：面试暴露薄弱点 → 学习补齐 → 复习巩固 → 再次面试验证。

> 当前状态：**v1.1**。覆盖 4 个岗位（Agent 工程师、大模型应用工程师、大模型算法工程师、AI Infra 工程师）各自的 30 天学习路径，taxonomy 中的 59 个主题全部有知识点：156 道面试题（含 15 道系统设计题）、5 个动手实验。内容经过一轮模型事实核查，评分员通过了 40 条用例的校准；但尚未经过人工审阅，均为 `draft`，欢迎纠错（见 [演进路线](docs/ARCHITECTURE.md#11-演进路线)）。

## 快速开始

```bash
git clone git@github.com:Transcendo/learn-agent-with-ai.git
```

```bash
cd learn-agent-with-ai && claude
```

在 Claude Code 中输入：

| 命令 | 作用 |
|---|---|
| `/learn` | 继续学习路径中的下一个主题（首次使用会先建档） |
| `/learn agent.loop` | 学习指定主题（也可以输入关键词，如 `/learn RAG 重排序`） |
| `/interview` | 按目标岗位来一场约 30 分钟的模拟面试 |
| `/interview type=design focus=agent` | 只考 Agent 方向的系统设计 |
| `/recall` | 复习到期题目 |
| `/progress` | 查看离目标岗位还差什么 |

使用 Codex、Cursor、Gemini CLI 等其它工具时，用自然语言说“开始学习 Agent 循环”或“来一场模拟面试”即可，它们会读取 [AGENTS.md](AGENTS.md)。

唯一的运行要求是 **Python 3.9+**（macOS 和大多数 Linux 自带），不需要安装任何依赖。Agent 会调用 `tools/lal.py` 记录作答、计算掌握度、安排复习和选题。你也可以自己运行：

```bash
python3 tools/lal.py status
```

**可选：会话开始时自动显示学习状态。** 在你自己的 `.claude/settings.local.json`（不会提交）中加入下面的配置，每次在仓库中启动 Claude Code 时会显示下一步和待复习题数：

```json
{
  "hooks": {
    "SessionStart": [
      { "hooks": [ { "type": "command", "command": "python3 tools/lal.py status" } ] }
    ]
  }
}
```

## 内容一览

| 领域 | 知识点 | 题目 | 说明 |
|---|---|---|---|
| Agent | 14 | 35 | Agent 循环、工具调用、ReAct、规划、反思、记忆、MCP、Skills、多智能体、Harness、Computer Use、安全、框架 |
| RAG | 8 | 21 | 切分、检索、重排、查询改写、评测、Agentic RAG、GraphRAG |
| 提示词与上下文工程 | 5 | 13 | 基础、思维链、结构化输出、上下文工程、提示注入 |
| 大模型与基础 | 16 | 46 | 机器学习与神经网络、注意力、Transformer、Embedding、分词、解码、架构与 MoE、预训练、SFT、PEFT、对齐、推理模型、长上下文、多模态、推理优化 |
| 评测与工程化 | 9 | 23 | LLM 评测、LLM-as-a-Judge、Agent 评测、基准、可观测性、成本延迟、护栏、推理服务、量化 |
| 系统设计与面试技能 | 7 | 18 | 设计方法论，企业知识库、智能客服、Coding Agent、Deep Research 四个案例，项目深挖、自我介绍 |

动手实验（只需 Python 标准库）：

| 实验 | 内容 |
|---|---|
| `ex.agent.mini-loop` | 最小 Agent 循环：工具调用、结果回填、错误处理、步数上限 |
| `ex.agent.mini-tool-server` | MCP 风格的极简 JSON-RPC 工具服务器 |
| `ex.rag.naive-to-hybrid` | BM25 + 稠密检索 + RRF 融合，用 recall@k 对比 |
| `ex.prompt.injection-defense` | 为会被注入的邮件助手加三层防御 |
| `ex.eval.judge-agreement` | 评委一致率、Cohen's kappa 与位置偏差 |

用 `python3 tools/lal.py coverage` 可以查看每个主题的覆盖情况。

## 仓库结构

```text
curriculum/   课程结构：主题分类、岗位能力模型、学习路径
knowledge/    知识点（每个主题一篇）
questions/    题库（参考要点、评分 rubric、追问链）
exercises/    动手实验
sources/      外部素材登记（GitHub 仓库、文章、论文）
playbooks/    各模式的执行流程（与具体 Harness 无关）
tools/        lal.py：记录、选题、路径推进、内容校验（零依赖）
.claude/      Claude Code 适配（skills、子代理）
learner/      你的私有学习状态（不会提交）
```

详见 [架构设计](docs/ARCHITECTURE.md) 与 [内容规范](docs/CONTENT_SPEC.md)。

## 贡献内容

1. 在 `sources/*.yaml` 中登记素材，或直接用 `/ingest <url>` 让 Agent 帮你提炼。
2. 按 `templates/` 编写知识点或题目，新内容设为 `status: draft`。`python3 tools/lal.py coverage --todo` 会列出最需要补的主题。
3. 运行 `python3 tools/lal.py lint`，0 错误后提交 PR，审核后改为 `status: reviewed`。

知识库只收录**用自己的话提炼的内容**，并注明出处，不搬运原文。规则见 [ARCHITECTURE §8](docs/ARCHITECTURE.md#8-知识来源策略)。

## 许可

代码采用 [MIT](LICENSE)，学习内容采用 [CC BY-SA 4.0](LICENSE-CONTENT.md)。贡献流程见 [CONTRIBUTING.md](CONTRIBUTING.md)。
