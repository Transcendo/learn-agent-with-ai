---
id: agent.computer-use
title: Computer Use / 浏览器 Agent
level: L3
prerequisites: [agent.tool-use, agent.safety]
tags: [computer-use, browser-agent, gui-agent, grounding, accessibility-tree, set-of-mark, webarena, osworld]
interview_weight: medium
sources:
  - id: src.claude-docs-computer-use
  - id: src.anthropic-developing-computer-use
  - id: src.claude-quickstarts
    path: computer-use-demo
  - id: src.paper-seeact
  - id: src.paper-set-of-mark
  - id: src.paper-webarena
  - id: src.paper-osworld
  - id: src.paper-mind2web
  - id: src.paper-webvoyager
  - id: src.browser-use
  - id: src.paper-indirect-prompt-injection
related_questions: [q.agent.0070, q.agent.0071]
related_exercises: []
status: draft
updated: 2026-11-18
---

## TL;DR

Computer Use Agent（也叫 GUI Agent）通过“**看屏幕 → 决定动作 → 点击、输入、滚动 → 再看屏幕**”的循环，像人一样操作电脑或浏览器。它让 agent 能使用没有 API 的软件，代价是慢、容易出错，而且网页和文档中的内容会直接进入模型的上下文，带来提示注入风险。工程重点有四个：观察方式、动作空间、grounding（把意图落到具体元素或坐标上），以及隔离、确认等安全措施。

## 为什么需要它

- **大量软件没有 API**：老旧的内部系统、桌面软件、只提供网页界面的 SaaS。为每个系统写集成成本很高。
- **长尾任务**：填表、跨系统搬运数据、在多个网站上比较信息，这些任务步骤多、变化快，难以逐一写成脚本。
- **传统 RPA 太脆弱**：基于固定选择器或坐标的脚本，页面一改版就失效。模型能理解页面语义，对改版的容忍度更高。

但要记住：**有 API 就优先用 API**。GUI 操作是最后的手段，因为它比直接调用接口更慢、更贵、更不可靠。

## 核心原理

```mermaid
flowchart LR
  T["任务"] --> AG["模型"]
  AG -->|"动作：click / type / scroll / key"| EX["执行器（虚拟机 / 容器 / 浏览器）"]
  EX -->|"截图、可访问性树、动作结果"| AG
  AG -->|"敏感动作"| HC{"人工确认"}
  HC -->|"同意"| EX
  AG -->|"完成或达到步数上限"| OUT["结果 + 操作记录"]
```

**1. 观察（Observation）**

| 方式 | 内容 | 优点 | 缺点 |
|---|---|---|---|
| 截图 | 屏幕像素 | 通用，任何界面都能用 | 小字难认，坐标定位容易偏；图片 token 消耗大 |
| DOM / 可访问性树（accessibility tree） | 元素的角色、名称、层级 | 精确，可以直接引用元素 | 只适用于浏览器或支持无障碍接口的应用；Canvas、自绘控件拿不到；页面大时文本很长 |
| 混合 | 截图上叠加元素编号，或截图配合元素列表 | 兼顾视觉语义和精确定位 | 实现更复杂 |

Set-of-Mark（SoM）提示法就是一种混合方式：先把图片分割成区域，在每个区域上标注编号，模型只需回答“点 12 号”。

**2. 动作空间（Action Space）**

- **坐标级**：`click(x, y)`、`type(text)`、`key("ctrl+s")`、`scroll`、`drag`、`wait`、`screenshot`。最通用，桌面和浏览器都适用，但最依赖 grounding。
- **元素级**：`click(element_id)`、`fill(element_id, text)`。依赖 DOM 或可访问性树，更稳定。
- **高层动作**：`navigate(url)`、`extract_table()`、`go_back()`。步数更少，但需要针对浏览器或具体应用实现。

动作空间越高层，可靠性越高，通用性越低。浏览器 agent 通常混用元素级和高层动作，桌面 agent 多以截图加坐标为主。

**3. Grounding**

模型知道“要点击‘提交’按钮”，不等于能给出正确的坐标或元素。SeeAct 的实验表明，在网页任务中，**把文字计划落到具体元素上（grounding）是主要瓶颈**，而结合 HTML 结构和视觉信息的方式效果最好。OSWorld 的分析也指出，模型的主要困难在 GUI grounding 和软件操作知识。

工程上的注意点：截图在发给模型前常被缩小，模型给出的坐标要按比例换算回真实屏幕；看不清小字时，可以放大局部区域再判断。

**4. 循环**

```python
def computer_use(task, max_steps=50):
    history = [system(RULES), user(task)]
    for _ in range(max_steps):
        obs = env.screenshot()                         # 也可以附带可访问性树
        act = model(history + [obs], tools=ACTIONS)
        if act.done:
            return verify(task, env)                   # 用环境状态核验，而不是相信模型的“完成了”
        if is_sensitive(act):                          # 付款、提交、删除、发送、同意条款……
            if not ask_human(describe(act, obs)):
                history.append(rejected(act)); continue
        result = env.execute(scale_to_screen(act))     # 坐标换算回真实分辨率
        history.append(compact(act, result))           # 旧截图要裁剪掉，否则上下文很快撑满
    return partial_result(history)
```

## 关键细节与变体

- **浏览器 Agent 与桌面 Agent**：浏览器 agent 可以通过自动化框架拿到 DOM、URL、网络状态，能精确操作元素、切换标签页；开源库如 browser-use 就是这类。桌面 agent 面对的是任意应用，通常只能依赖截图和操作系统的无障碍接口，难度更高。
- **厂商形态**（截至 2026 年，接口和动作列表仍在快速变化，以下仅为例子）：Anthropic 以工具形式提供 computer use，由开发者自己的环境执行动作并返回截图；OpenAI 等厂商也推出了操作浏览器的 agent 产品。官方参考环境通常是一个带虚拟显示器的容器。
- **批量动作**：一次规划多个动作（点击 → 输入 → 截图）可以减少往返，但如果需要人工确认，必须在每个动作执行前检查，而不是整批放行。
- **上下文管理**：截图很占 token。常见做法是只保留最近几张截图，旧步骤只留文字记录。
- **与其它工具组合**：同一个 agent 可以同时拥有 shell、文件编辑和 GUI 工具，能用命令行完成的就不走 GUI。

## 工程实践与权衡

**可靠性问题**

| 现象 | 原因 | 对策 |
|---|---|---|
| 点错位置 | grounding 偏差、截图缩放没换算 | 元素级动作优先；坐标换算；点击前描述目标元素 |
| 以为成功了，其实没有 | 不检查动作结果 | 每步之后截图核验；结束时用环境状态判定 |
| 页面没加载完就操作 | 时序问题 | 等待页面稳定再观察；显式的 `wait` |
| 被弹窗、cookie 横幅、验证码卡住 | 页面状态不可预期 | 遇到验证码或登录直接交还给人，不尝试绕过 |
| 长任务越做越偏 | 错误累积、上下文膨胀 | 拆分子任务、步数上限、定期对照任务目标 |
| 慢 | 每一步都要截图、推理、执行 | 能用 API 或高层动作的步骤不走像素级操作 |

**安全**（→ `agent.safety`）

- **网页内容是不可信输入**：网页文字、图片里都可能藏有指令，模型有可能照着执行。这是典型的间接提示注入。
- **隔离**：在专用虚拟机或容器中运行，权限最小化；不让 agent 接触登录凭证等敏感数据；网络访问按域名白名单放行。
- **不可逆动作要人工确认**：付款、下单、发送消息、删除、提交表单、接受服务条款。这类判断放在执行器里，而不是只写在提示词里。
- **审计**：保存每一步的截图和动作，方便回放和事后追查。
- **登录态风险**：在已登录的会话中操作，被注入后的破坏面更大。尽量使用权限受限的专用账号。

**评测**

- **WebArena**：自托管的可复现网站（电商、论坛、代码协作、内容管理），按最终功能是否正确判定任务完成。
- **OSWorld**：真实操作系统环境，每个任务带初始状态配置和基于执行结果的检查脚本。
- **Mind2Web**：基于真实网站采集的离线数据集，可以评估逐步的动作选择。
- **WebVoyager**：在真实在线网站上端到端评测。真实网站会变化，结果难以复现。
- 自己的业务要建**可重置的测试环境**和**按最终状态判定的检查器**，同时统计步数、耗时、人工介入次数和误操作次数。

## 常见误区

- **有 API 也用 GUI**：更慢、更贵、更不稳定。
- **只靠提示词约束危险操作**：被注入时，提示词约束会失效，确认机制必须在执行层实现。
- **在用户的日常环境里直接运行**：一旦出错或被注入，影响的是用户的真实账号和数据。
- **相信模型的“已完成”**：需要用截图或环境状态核验。
- **只看公开基准分数**：公开环境和自己的业务界面差别很大，要在自己的场景里测。

## 面试视角

- 高频问法：
  - “Computer Use Agent 是怎么观察和操作界面的？截图和可访问性树各有什么优缺点？grounding 难在哪里？”（→ `q.agent.0070`）
  - “设计一个帮员工在内部网页系统里自动提交报销单的浏览器 agent，你怎么保证可靠和安全？”（→ `q.agent.0071`）
- 回答框架：**为什么需要 GUI 操作（以及什么时候不该用）→ 观察方式 → 动作空间 → grounding → 循环与核验 → 可靠性问题 → 隔离、确认、注入防护 → 可复现的评测环境**。

## 动手

仓库内暂无实验。可以参考 claude-quickstarts 中的 `computer-use-demo`（容器化的参考环境），或用 browser-use 在本地测试网页上完成一个多步表单任务，记录失败步骤属于观察、grounding 还是时序问题。

## 参考来源

- [Computer use tool（Claude Platform Docs）](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool) — `src.claude-docs-computer-use`（agent 循环、坐标换算、核验提示、隔离与人工确认建议）
- [Developing a Computer Use Model](https://www.anthropic.com/news/developing-computer-use) — `src.anthropic-developing-computer-use`
- [claude-quickstarts · computer-use-demo](https://github.com/anthropics/claude-quickstarts) — `src.claude-quickstarts`
- [GPT-4V(ision) is a Generalist Web Agent, if Grounded（SeeAct）](https://arxiv.org/abs/2401.01614) — `src.paper-seeact`（grounding 是主要瓶颈）
- [Set-of-Mark Prompting](https://arxiv.org/abs/2310.11441) — `src.paper-set-of-mark`
- [WebArena](https://arxiv.org/abs/2307.13854) — `src.paper-webarena`
- [OSWorld](https://arxiv.org/abs/2404.07972) — `src.paper-osworld`
- [Mind2Web](https://arxiv.org/abs/2306.06070) — `src.paper-mind2web`
- [WebVoyager](https://arxiv.org/abs/2401.13919) — `src.paper-webvoyager`
- [browser-use](https://github.com/browser-use/browser-use) — `src.browser-use`
- [Not What You've Signed Up For: Indirect Prompt Injection](https://arxiv.org/abs/2302.12173) — `src.paper-indirect-prompt-injection`
