---
id: infra.guardrails
title: 护栏与内容安全
level: L2
prerequisites: [prompt.injection, prompt.structured-output]
tags: [guardrails, moderation, pii, validation, jailbreak, prompt-injection, fail-safe]
interview_weight: medium
sources:
  - id: src.owasp-llm-top10
  - id: src.paper-llama-guard
  - id: src.aie-book
    path: chapter-summaries.md
    anchor: Chapter 10. AI Engineering Architecture and User Feedback
  - id: src.openai-cookbook
    path: examples/How_to_use_guardrails.ipynb
  - id: src.claude-cookbooks
    path: misc/building_moderation_filter.ipynb
related_questions: [q.infra.0006, q.infra.0007]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

护栏（guardrails）是放在模型**外部**的一组独立检查，分布在输入、上下文与工具、输出等环节，用来拦截或修正有害、越权、泄露隐私、违反业务策略或格式不合法的内容。任何单层检查都不可靠，所以要做**多层防御**，并为每层预先定义**失败时怎么办**（拦截、降级、转人工）。

## 为什么需要它

- **提示词不等于约束**：在系统提示中写“不要泄露其他用户信息”，模型多数时候会遵守，但无法保证。越狱（jailbreak）和提示注入（prompt injection）会专门针对这种约束进行攻击。
- **输出会进入下游**：模型输出可能被渲染成网页、拼接进 SQL、作为工具参数执行，或者直接交给另一个系统。未经校验的输出就是攻击面（OWASP 将其列为“不当输出处理”）。
- **合规要求**：PII（个人可识别信息）、金融和医疗等领域有明确的监管要求，需要可审计、可证明的控制措施，而不是“模型应该会遵守”。
- **不可信的输入不止来自用户**：检索到的文档、网页、工具返回结果都可能包含恶意指令（间接注入）。

## 核心原理

```mermaid
flowchart LR
  U["用户输入"] --> I["输入护栏<br/>长度与频率限制 / 越狱与注入检测<br/>离题与有害分类 / PII 检测与脱敏"]
  I --> C["上下文组装<br/>按用户权限过滤检索结果<br/>标记不可信内容"]
  C --> M["LLM"]
  M --> T["工具调用护栏<br/>参数校验 / 权限检查<br/>高风险操作人工确认"]
  T --> M
  M --> O["输出护栏<br/>结构校验 / 内容安全分类<br/>PII 与机密泄露检测 / 业务策略检查"]
  O --> R["用户 / 下游系统"]
  I -.->|"拦截"| F["安全回复 / 转人工"]
  O -.->|"拦截"| F
```

**检查的实现方式**

| 类型 | 例子 | 特点 |
|---|---|---|
| 规则与确定性检查 | 正则（手机号、证件号）、关键词与白名单、长度限制、金额上限、JSON Schema | 快、便宜、可解释；容易被改写绕过，覆盖面有限 |
| 专用分类器 | 内容审核（moderation）接口、安全分类模型（如 Llama Guard 按风险分类体系对输入和输出分别分类）、注入检测模型 | 覆盖语义层面的风险；有误判，需要调整阈值 |
| LLM 策略检查 | 让 LLM 按业务策略判断回复是否越权承诺、是否离题 | 灵活，能处理复杂策略；更慢、更贵，而且自身也可能被注入 |
| 代码中的业务约束 | 退款金额由后端计算、只能查询当前用户的订单 | 最可靠：不依赖模型的判断 |

一个基本原则：**能在代码和权限层面保证的，就不要依赖模型或分类器**。例如“不能看到其他用户的数据”，应该通过检索和工具的权限过滤来实现，而不是靠输出检测去拦截。

```python
def handle(req, user):
    if not input_guard.check(req.text).allowed:              # 便宜的规则 + 分类器
        return SAFE_REPLY
    ctx = retrieve(req.text, acl=user.permissions)           # 权限在检索层强制执行
    for attempt in range(2):
        out = llm(build_prompt(req, ctx))
        parsed, err = validate_schema(out, ReplySchema)      # 结构 + 字段语义校验
        if err:
            req = req.with_feedback(err); continue           # 把错误回填，有限次重试
        verdict = output_guard.check(parsed, policy=POLICY)  # 内容安全 / PII / 业务策略
        if verdict.allowed:
            return parsed
        log_block(verdict)                                   # 记录命中的规则，用于评估误杀
        break
    return fallback(user, reason="guardrail")                # 失败安全：模板回复或转人工
```

## 关键细节与变体

**PII 处理**

- **检测**：格式固定的信息（手机号、证件号、银行卡号）用正则匹配，有校验位的（如身份证号、银行卡号的 Luhn 校验）再做校验以减少误报；姓名、地址等用 NER 模型或专用检测服务。
- **处理方式**：掩码（`138****1234`）、删除，或者用可逆的占位符替换（假名化，pseudonymization），在需要时由受控服务还原。
- **作用位置**：发送给外部模型之前、写入日志和 trace 之前、输出给用户之前。数据最小化原则：模型不需要的字段一开始就不要放进上下文。

**越狱与注入的分层防御**（详见 `prompt.injection`、`agent.safety`）：没有任何一层能单独解决，需要组合：输入分类器 → 用分隔符或标签把不可信内容标记为“数据”→ 工具最小权限 → 输出检查 → 高风险操作人工确认。目标是**即使某一层被绕过，损失也有上限**。

**结构化校验**：即使模型或接口支持结构化输出（constrained decoding / JSON mode），仍然要在应用层校验：枚举值是否合法、数值范围、字段之间的一致性、引用的 ID 是否真实存在。校验失败时，把错误信息回填给模型进行有限次重试；仍失败则走降级路径。

**失败安全（fail-safe）**

| 策略 | 含义 | 适用 |
|---|---|---|
| 失败即拒绝（fail-closed） | 检查失败或护栏服务不可用时，拒绝或使用安全模板 | 高风险：涉及资金、隐私、法律承诺、执行操作 |
| 失败即放行（fail-open） | 护栏服务异常时放行，但记录日志并告警 | 低风险、对可用性要求高的场景 |
| 降级 | 改用更保守的模板回复、只读模式，或转人工 | 大多数面向客户的场景 |

拒绝时给用户的提示不要暴露检测细节（例如“命中了规则 X”），以免攻击者据此调整攻击方式。

**流式输出的冲突**：输出护栏需要看到完整内容，而流式输出会边生成边展示。常见折中：按句子或段落缓冲后检查；先流式展示、发现问题后撤回（体验较差）；高风险场景不使用流式输出。

## 工程实践与权衡

- **误杀与漏放都要衡量**：在标注过的数据集（包含正常请求、边界请求和红队攻击样本）上分别统计误杀率（false positive，正常请求被拦）和漏放率（false negative，违规内容通过），按类别调整阈值。只追求拦截率会严重损害体验。
- **延迟**：先运行便宜的规则检查；分类器可以与主模型调用并行执行，命中时取消主调用；LLM 策略检查只用于高风险环节。
- **可观测**：记录每次护栏判定和命中的规则，监控拦截率的变化。拦截率突然上升，可能是遭到攻击，也可能是护栏或模型版本更新导致的误杀。
- **护栏放在哪里**：可以放在应用代码中、模型网关中，或作为独立服务。集中放在网关便于统一管理策略，但难以使用业务上下文。
- **持续红队测试**：用 OWASP LLM Top 10 等清单检查覆盖面，把新出现的绕过方式加入评测集。

## 常见误区

- **把系统提示当作护栏**：提示词只能降低违规概率，无法提供保证。
- **只依赖 LLM 自检**：自检模型同样可能被注入或越狱，应作为多层防御中的一层。
- **认为结构化输出模式能保证业务正确**：它只保证格式，不保证字段值合理。
- **拦截之后直接报错**：没有降级路径，用户体验很差，还可能让上游系统反复重试。
- **只测拦截率不测误杀**：上线后正常用户被大量误拦。
- **日志中保留原始 PII**：护栏只做了模型侧的处理，没有覆盖日志和 trace。

## 面试视角

- 高频问法：
  - “怎么为 LLM 应用设计护栏？输入、输出各做什么？护栏失败时怎么办？”（→ `q.infra.0006`）
  - “面向客户的客服机器人，要求不泄露隐私、不乱承诺、输出给下游的 JSON 必须合法，你怎么设计？怎么衡量护栏效果？”（→ `q.infra.0007`）
- 回答框架：**风险清单 → 分层架构（输入 / 上下文与工具 / 输出）→ 每层的实现方式及取舍 → 能用代码和权限保证的不交给模型 → 失败安全策略 → 误杀 / 漏放评估与持续红队测试**。

## 动手

暂无。可以参考 OpenAI Cookbook 的 `examples/How_to_use_guardrails.ipynb`（输入护栏与主调用并行执行），以及 Claude Cookbooks 的 `misc/building_moderation_filter.ipynb`。

## 参考来源

- [OWASP Top 10 for LLM Applications](https://genai.owasp.org/llm-top-10/) — `src.owasp-llm-top10`（提示注入、敏感信息泄露、不当输出处理、过度代理等风险清单）
- [Llama Guard: LLM-based Input-Output Safeguard for Human-AI Conversations](https://arxiv.org/abs/2312.06674) — `src.paper-llama-guard`（按风险分类体系对输入和输出分类）
- [AI Engineering 配套资源：章节摘要（第 10 章）](https://github.com/chiphuyen/aie-book/blob/main/chapter-summaries.md) — `src.aie-book`（护栏在应用架构中的位置）
- [OpenAI Cookbook: How to use guardrails](https://github.com/openai/openai-cookbook/blob/main/examples/How_to_use_guardrails.ipynb) — `src.openai-cookbook`
- [Claude Cookbooks: building_moderation_filter.ipynb](https://github.com/anthropics/claude-cookbooks/blob/main/misc/building_moderation_filter.ipynb) — `src.claude-cookbooks`
