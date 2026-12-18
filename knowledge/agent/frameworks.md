---
id: agent.frameworks
title: 主流 Agent 框架对比
level: L2
prerequisites: [agent.loop]
tags: [frameworks, langgraph, langchain, llamaindex, autogen, smolagents, agent-sdk, selection]
interview_weight: medium
sources:
  - id: src.anthropic-building-effective-agents
    anchor: When and how to use frameworks
  - id: src.hf-agents-course
    path: units/en/unit2
  - id: src.ms-ai-agents-for-beginners
    path: 02-explore-agentic-frameworks
  - id: src.paper-autogen
  - id: src.ms-agent-framework
related_questions: [q.agent.0061, q.agent.0062]
related_exercises: []
status: reviewed
updated: 2026-12-18
---

## TL;DR

Agent 框架替你写好了循环、工具 schema、状态持久化、多 Agent 编排、tracing 这些样板代码，代价是多了一层抽象，提示词和控制流变得不那么透明。框架更新很快，面试真正考察的是：**能说清各类框架处在哪一层、把什么抽象掉了，并能根据需求做选型和取舍**。具体 API 不是重点。

## 为什么需要它

从零写一个生产可用的 Agent，除了 `agent.loop` 中的核心循环，还要处理很多事情：把工具转换成各家模型要求的 schema、流式输出、重试和超时、会话状态持久化与恢复、在关键步骤暂停等待人工审批、多个 Agent 之间的路由和交接、tracing 与评测、接入向量库和各种数据源。框架把这些通用部分做成了组件。

另一方面，Anthropic 在《Building Effective Agents》中的建议也值得记住：很多模式只需几十行代码就能直接调用 API 实现。框架的抽象层可能把真实的提示词和模型响应藏起来，增加调试难度；如果使用框架，一定要理解它底层实际做了什么。

## 核心原理

**按“抽象层次”分类**（每类举的例子只用来帮助定位，生态变化快，以各项目的现状为准）：

| 类别 | 核心抽象 | 擅长 | 代价 | 例子 |
|---|---|---|---|---|
| 直接用模型 API | 你自己的循环 | 完全透明、依赖最少 | 样板代码都要自己写 | 各厂商官方 SDK 的工具调用 |
| 厂商 Agent SDK | Agent、工具、交接、guardrail 等轻量原语 | 贴近模型的新能力，概念少 | 往往偏向某一家模型 | OpenAI Agents SDK、Claude Agent SDK、Google ADK |
| 组件与集成库 | 可组合的链和大量集成 | RAG、数据接入、快速原型 | 抽象层多，调试时要“穿透”多层 | LangChain、LlamaIndex |
| 图 / 状态机编排 | 节点、边、共享状态、检查点 | 流程可控、可以中断和恢复、便于人工审批、适合长时间运行 | 需要预先设计图，学习成本较高 | LangGraph |
| 多 Agent 对话 / 角色 | Agent 之间的对话、角色分工 | 多 Agent 实验和原型 | 控制流隐含在对话里，生产环境可控性差 | AutoGen（已停止维护，官方建议迁移到 Microsoft Agent Framework）、CrewAI |
| 代码即行动 | 模型直接写代码作为行动 | 一步完成多次工具组合，表达力强 | 必须配合安全的代码执行环境 | smolagents |
| 现成 harness / 运行时 | 带工具、权限、压缩、子 Agent 的完整 Agent | 编码、文件操作等通用任务，开箱即用 | 定制空间受限于它提供的扩展点 | 以 SDK 或无头模式使用的 coding agent |
| 低代码平台 | 可视化流程和插件 | 业务人员搭建、快速上线 | 复杂逻辑难以表达，难以版本化和测试 | Dify、Coze 一类平台 |

```mermaid
flowchart TD
  Q["需求是什么？"] --> A{"步骤固定、逻辑简单？"}
  A -->|"是"| R["直接调用 API + 少量代码"]
  A -->|"否"| B{"需要复杂分支、持久化、人工审批？"}
  B -->|"是"| G["图 / 状态机编排"]
  B -->|"否"| C{"主要是知识库 / 数据接入？"}
  C -->|"是"| L["组件与集成库"]
  C -->|"否"| D{"通用的代码或文件操作任务？"}
  D -->|"是"| H["复用现成 harness / Agent SDK"]
  D -->|"否"| S["厂商 Agent SDK 或自研薄层"]
```

## 关键细节与变体

**选型维度清单**：

1. **控制流透明度**：能否看到并修改每一次发给模型的完整提示词？流程是显式定义的，还是隐含在框架内部？
2. **状态与恢复**：是否支持检查点、断点续跑、在某个节点暂停等待人工审批？
3. **可观测性**：能否接入 tracing（如基于 OpenTelemetry 的方案），在 trace 中看到每一步的输入输出和 token？
4. **模型无关性**：更换模型厂商的成本有多高？
5. **生态**：是否支持 MCP、常用向量库和你需要的数据源？
6. **工程属性**：语言（Python / TypeScript）、并发与部署方式、API 稳定性、版本升级的历史、许可证、社区活跃度。
7. **安全能力**：有没有工具权限控制、代码执行沙箱、人工审批的钩子？

**生态变化的一个例子**：AutoGen 曾是多 Agent 对话框架的代表，但它的仓库已声明停止维护，微软建议新用户改用 Microsoft Agent Framework，并提供了迁移指南。这说明选型时要把项目的维护状态和迁移成本算进去，业务代码也不宜直接依赖框架的类型。

**“自研薄层”是常见的生产选择**：循环、工具注册、tracing 由自己掌控，框架只作为组件库使用，比如借用它的文档加载器或某个集成。工具则尽量通过 MCP 暴露，这样换框架时工具层不用重写（见 `agent.mcp`）。

## 工程实践与权衡

- **从原型到生产**：原型阶段用高层框架追求速度；进入生产前评估调试难度、性能和升级风险，必要时把关键路径下沉到更低的抽象层。
- **隔离框架依赖**：在框架外包一层自己的接口（如 `Agent.run()`、`ToolRegistry`），业务代码不直接依赖框架的类型，降低被锁定的风险。
- **固定版本 + 回归评测**：Agent 框架迭代快、破坏性变更多。锁定版本，并用一套评测集（见 `eval.agent-eval`）验证每次升级。
- **小规模对比**：用两个候选方案实现同一个小任务，比较代码量、能否看清提示词、出错时的排查难度，以及 trace 质量。
- **不要让框架决定架构**：先根据任务确定是 workflow 还是 agent、单 Agent 还是多 Agent（见 `agent.overview`、`agent.multi-agent`），再挑能表达这种架构的框架。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# ❌ Anti-Pattern：业务代码直接绑定框架内部类型，升级即全仓爆改且提示词黑盒
from some_framework import GraphBuilder, FrameworkMessage  # 强耦合特定框架版本

def bad_handle_ticket(ticket_id: str):
    graph = GraphBuilder().add_node("agent", magic_prebuilt_agent).compile()
    raw = graph.invoke({"messages": [FrameworkMessage(content=ticket_id)]})
    return raw["messages"][-1].content  # 无法看清实际发出的 Prompt，也难以替换底层框架

# ✅ Production Pattern：防腐层接口隔离 + 显式组装提示词 + 统一 Trace 透视
class AgentRunner(Protocol):
    def run(self, req: AgentRequest) -> AgentResponse: ...

class AuditedAdapter(AgentRunner):
    def __init__(self, backend: Callable[[list[dict]], dict], trace_sink):
        self._backend, self._trace = backend, trace_sink

    def run(self, req: AgentRequest) -> AgentResponse:
        messages = build_explicit_messages(req)  # Prompt 由业务层显式掌控，拒绝黑盒模板
        t0 = time.monotonic()
        raw = self._backend(messages)            # 底层可无痛切换裸 SDK / LangGraph / 新框架
        self._trace.emit(prompt=messages, output=raw, latency_ms=(time.monotonic() - t0) * 1000)
        return AgentResponse(text=raw["text"], tokens=raw["usage"]["total_tokens"])
```

### 工程参考量级

> 以下为生产选型与维护成本的典型量级对照（不含模型推理本身耗时，用于权衡抽象收益与维护代价）：

| 方案层 | 典型核心引擎代码 / 额外开销 | 调试与升级特征 | 常见拐点建议 |
|---|---|---|---|
| 裸官方 SDK 薄循环 | 约 `150–400` 行自研胶水；框架额外开销 `< 1–5 ms/步` | 提示词 100% 透明，调用栈浅，几乎无第三方破坏性升级风险 | 工具数 `≤ 5`、单步或短程循环、无需跨小时挂起恢复时总拥有成本最低 |
| 图 / 状态机编排（带检查点） | 需接入状态存储，序列化/落盘额外延迟约 `5–50 ms/步` | 显式图拓扑利于审计；但需维护框架大版本迁移（历史上生态大版本周期常在 `3–9` 个月量级） | 存在多分支人工审批挂起、长程断点续跑、并发子流程编排时收益显著 |
| 多层重抽象集成库 | 调用栈常达 `10–30` 层，隐式内置提示模板 | 线上排障（定位真实发送的 Prompt 与 Schema）成本往往高出一个数量级 | 仅将其当工具箱借用特定文档解析/连接器组件，关键循环保留在自研薄层 |
| 防腐层 + MCP 解耦 | 额外维护 1 层薄 Adapter（约 `50–150` 行） | 切换编排框架时影响面收敛在适配层，业务代码与 MCP 工具层零重写 | 进入生产环境前必做，配合固定依赖版本与回归评测集锁住行为 |

## 常见误区

- **只报框架名**：问到原理时只会说“用 LangChain 实现的”，讲不清底层的循环和提示词。
- **认为框架决定 Agent 的质量**：质量主要取决于工具设计、上下文、提示词和评测，框架只影响开发效率和可控性。
- **为了用多 Agent 框架而拆出多个 Agent**：增加成本和失败点，却没有带来收益。
- **从不查看框架实际发出的提示词**：出了问题无从排查。
- **背诵具体版本的 API**：很快就会过时。面试更看重分类、取舍和迁移策略。

## 面试视角

- 高频问法：“你了解哪些 Agent 框架？它们怎么分类？你会怎样选型？”（→ `q.agent.0061`）
- 场景题：“原型用高层框架很快做出来了，上线后调试困难、升级频繁出问题，你会怎么决策？”（→ `q.agent.0062`）
- 回答框架：**先讲框架帮你做了什么 → 按抽象层次分类，每类说清优点和代价 → 选型维度 → 结合自己项目说明为什么这样选、踩过什么坑 → 怎样降低锁定风险**

## 动手

**自检架构对比实验（约 60 分钟）**：在同一个“带人工审批挂起节点的双工具退款/工单 Agent”（一个只读查单工具 + 一个需审批的写操作工具）上，分别用 **A. 直接调用官方模型 API 的自研薄循环** 与 **B. 任选一个图编排框架** 落地实现，并填写以下生产评估表：

1. **核心代码与依赖**：统计各自手写代码行数与引入的第三方传递依赖数量。
2. **提示词透明度验证**：在不改业务代码的前提下，打印每一轮实际发往模型的完整 `messages` 与工具 JSON Schema，记录定位与拦截修改所需步骤。
3. **故障与恢复演练**：故意在第二个工具中注入超时异常并在审批节点模拟进程重启，对比两种方案的异常堆栈排查效率与状态恢复代码复杂度。
4. **防腐层抽象**：把两套实现统一收敛到同一个 `AgentRunner` 接口后，验证业务调用方能否通过修改 1 行配置完成切换。

## 参考来源

- [Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) — `src.anthropic-building-effective-agents`（建议优先直接调用 API、框架抽象可能掩盖提示词的风险）
- [Hugging Face Agents Course：Unit 2](https://github.com/huggingface/agents-course/tree/main/units/en/unit2) — `src.hf-agents-course`（smolagents、LlamaIndex、LangGraph 三类框架入门）
- [AI Agents for Beginners：02-explore-agentic-frameworks](https://github.com/microsoft/ai-agents-for-beginners/tree/main/02-explore-agentic-frameworks) — `src.ms-ai-agents-for-beginners`（框架的作用与选型）
- [AutoGen](https://arxiv.org/abs/2308.08155) — `src.paper-autogen`（以多 Agent 对话为核心抽象的框架设计）
- [Microsoft Agent Framework](https://github.com/microsoft/agent-framework) — `src.ms-agent-framework`（AutoGen 的官方后继项目；AutoGen 仓库 README 中有停止维护说明与迁移指南链接）
