---
id: prompt.structured-output
title: 结构化输出
level: L2
prerequisites: [prompt.basics, llm.decoding]
tags: [structured-output, json-schema, constrained-decoding, json-mode, function-calling, pydantic]
interview_weight: high
sources:
  - id: src.openai-cookbook
    path: examples/Structured_Outputs_Intro.ipynb
  - id: src.anthropic-courses
    path: prompt_engineering_interactive_tutorial
    anchor: 05_Formatting_Output_and_Speaking_for_Claude
  - id: src.paper-guided-generation
  - id: src.outlines
  - id: src.paper-format-restrictions
  - id: src.dottxt-say-what-you-mean
related_questions: [q.prompt.0006, q.prompt.0007, q.prompt.0008, q.prompt.0014]
related_exercises: [ex.prompt.schema-repair-loop]
status: reviewed
updated: 2026-12-18
---

## TL;DR

结构化输出（structured output）是让模型按预先定义的结构（通常是 JSON Schema，也可以是枚举、正则或语法）生成**机器可解析**的结果，供下游代码直接使用。可靠性从低到高依次是：提示词约束 → JSON 模式 → 工具调用 schema → 约束解码（constrained decoding）。无论用哪种，程序侧的校验都不能省，因为**格式正确不等于内容正确**。

## 为什么需要它

LLM 应用中，模型的输出往往要交给程序处理：信息抽取后入库、分类结果用于路由、工具参数用于执行、字段用于渲染界面。自由文本很难稳定解析，常见的失败有：

- 在 JSON 前后多出一句“好的，以下是结果：”，或者加上 Markdown 代码块标记
- 语法错误：缺少引号、多出尾逗号、括号不闭合
- 被 `max_tokens` 截断，JSON 不完整
- 缺少字段、类型不对（`"3"` 和 `3`）、枚举值写成了同义词
- 原文中没有的信息被“编”出来填进必填字段

这些问题量小时靠正则修补还能应付，规模一大就会成为线上故障的主要来源。

## 核心原理

主流做法按可靠性排列：

| 方法 | 做法 | 能保证什么 |
|---|---|---|
| 提示词约束 | 在提示词中描述格式、给出示例，用标签包裹输出 | 什么都不保证，只是提高概率 |
| 预填充 | 让 assistant 回复以 `{` 开头（部分 API 支持） | 减少开头的多余文字 |
| JSON 模式 | 厂商提供的开关，保证输出是合法 JSON | 语法合法，**不保证符合 schema** |
| 工具调用 / Function Calling | 把目标结构定义为工具的参数 schema，让模型“调用”这个工具 | 取决于是否启用严格模式；非严格时仍可能不符合 schema |
| 原生结构化输出 / 约束解码 | 把 schema 编译成语法，在解码时屏蔽不合法的 token | 输出符合 schema（在实现支持的 schema 子集内） |

**约束解码的原理**：模型每一步会对整个词表输出 logits。约束解码在采样前，根据“到目前为止已生成的内容 + 目标语法”算出哪些 token 可以合法地接在后面，把其余 token 的概率置零（logits 设为负无穷），然后只在合法 token 中采样。

```python
state = grammar.initial_state()          # 由 JSON Schema / 正则 / CFG 编译而来
while not state.is_final():
    logits = model.next_token_logits(prefix)
    allowed = state.allowed_tokens()     # 预先在词表上建好索引，查询开销小
    logits[~allowed] = -inf              # 屏蔽会破坏格式的 token
    tok = sample(logits)
    prefix.append(tok); state = state.advance(tok)
```

难点在于 token 和字符不是一一对应的：一个 token 可能包含多个字符，甚至跨越 JSON 的结构边界（例如 `",` 合在一个 token 里）。Outlines 的做法是把正则或语法转换成有限状态机，并在词表上预先建立“状态 → 可接受 token”的索引，因此每步解码的额外开销很小。开源推理框架普遍提供类似的语法约束生成能力。

**完整的生产链路**：

```mermaid
flowchart LR
  G["生成（带 schema）"] --> P["解析 JSON"]
  P --> S["Schema 校验"]
  S --> B["业务规则校验"]
  B -->|"通过"| OK["交给下游"]
  P -->|"失败"| R["带错误信息重试（有上限）"]
  S -->|"失败"| R
  B -->|"失败"| R
  R --> G
  R -->|"超过上限"| FB["兜底：人工 / 默认值 / 报错"]
```

## 关键细节与变体

- **格式保证不等于语义保证**：约束解码只保证“长得对”。原文中没有的值，模型仍然可能编出来填进必填字段。缺失信息应该允许 `null` 或提供 `"unknown"` 枚举值，否则就是在逼模型编造。
- **字段顺序会影响质量**：模型按顺序生成字段。应该把推理或证据字段放在结论字段之前（例如 `evidence` 在前、`label` 在后），让结论以证据为条件生成；顺序反了，“理由”就变成事后补充。
- **格式约束可能影响推理**：有研究报告，严格的格式约束会降低某些推理任务的表现；也有人对其实验设置提出质疑，结论依赖任务、模型和实现。稳妥的做法是：保留一个自由文本的推理字段，或者分两步，先自由推理，再转换成结构化格式。
- **Schema 支持的是子集**：厂商的结构化输出通常只支持 JSON Schema 的一个子集，可能对可选字段、额外属性、嵌套深度和递归有限制。具体以所用 API 的文档为准，并在 CI 中加入 schema 兼容性测试。
- **编译开销**：部分实现第一次使用新 schema 时需要编译语法，可能增加首次请求的延迟，之后会被缓存。
- **长文本字段**：如果输出中包含代码或大段带引号的文本，JSON 转义容易出错。可以考虑使用 XML 标签分隔，或者把长文本单独输出。
- **拒答与截断**：模型因为安全策略拒答，或者输出被截断时，结果都可能不符合 schema。要检查停止原因（stop reason），并单独处理这两种情况。
- **常用库**：Python 中常用 Pydantic 定义 schema 并做校验，也有封装好“定义 schema → 调用 → 校验 → 重试”流程的库。

## 工程实践与权衡

| 场景 | 推荐做法 |
|---|---|
| 调用厂商 API，需要稳定 JSON | 优先使用原生结构化输出或严格模式的工具调用，再加 Pydantic 校验 |
| 自部署开源模型 | 在推理框架中启用语法约束生成 |
| 模型或 API 不支持约束 | 提示词 + 示例 + 预填充 + 解析失败后带错误重试 |
| 输出内容主要是长文本，只需少量元数据 | 使用 XML 标签分区，不必强行塞进 JSON |

**Schema 设计建议**：结构尽量扁平；能用枚举就用枚举；每个字段写清楚 `description`（这些描述本身也是提示词）；明确缺失值的表示方式；数组设置合理的上限。

**评测指标**：解析成功率、schema 通过率、字段级准确率（按字段分别统计）、重试率，以及因为重试带来的额外延迟。

### 生产代码对照（Anti-Pattern vs Production Pattern）

```python
# ❌ Anti-Pattern：忽视 stop_reason 直接 json.loads，截断和拒答盲目重试，缺跨字段业务校验
def extract_bad(llm, prompt: str) -> dict:
    for _ in range(5):
        try:
            return json.loads(llm(prompt, max_tokens=256)["content"])  # 忽略 refusal/截断与业务错误
        except json.JSONDecodeError:
            prompt += "\n格式不对，请重新输出合法 JSON"                # 无字段路径，截断后原样重试必空转
    raise RuntimeError("failed")

# ✅ Production Pattern：优先级分型（拒答快退 / 截断扩预算 / 路径级定向回填）+ 业务校验 + 兜底
def extract_prod(llm, messages: list, schema: dict, biz_check, max_retries: int = 2) -> Result:
    budget = 256
    for attempt in range(max_retries + 1):
        resp = llm(messages, max_tokens=budget)
        if resp["stop_reason"] == "refusal":                          # 1. 安全拒答：立即快退，不盲目重试
            return Result(ok=False, status="refusal")
        if resp["stop_reason"] == "max_tokens":                       # 2. 截断：翻倍预算（设上限）再试
            budget = min(budget * 2, 1024)
            messages.append({"role": "user", "content": f"上次被截断，已扩容至 {budget} tokens，请输出完整 JSON"})
            continue
        errs, data = parse_and_validate(resp["content"], schema, biz_check)  # 3. 防 bool==int + 跨字段校验
        if not errs: return Result(ok=True, status="ok", data=data)
        if attempt < max_retries:                                     # 4. JSONPath 精准回填，一轮修齐
            messages.append({"role": "user", "content": "请修复：\n" + "\n".join(f"- {e.path}: {e.message}" for e in errs)})
    return Result(ok=False, status="fallback", data=safe_default())   # 5. 重试耗尽走可控兜底
```

### 工程参考量级

> 以下公式与参考表用于评估结构化输出方案的解码开销、重试尾延迟放大倍数与 Schema 复杂度边界。

- **重试期望开销与尾延迟公式**：设首通率为 `p`、带定向反馈修复的次轮通过率为 `q`，最大重试 `R` 次（常见 `R = 1–2`），则平均调用次数为 `1 + (1 - p) + (1 - p)(1 - q) + ...`。若首通率 `p = 0.80`，尽管均值仅增加 ~0.25 次调用，但 **P95 延迟会直接放大至 2×–3×**；若遇到 `max_tokens` 截断却不扩预算，失败样本将吃满全部重试配额并拉爆 P99。
- **不同约束机制的工程开销对照**：

| 约束方式 | 语法/Schema 违规率 | 首次 Schema 编译开销 | 单步解码额外开销 | 不可省略的程序侧防线 |
|---|---|---|---|---|
| 提示词 + Few-shot | 较高（依赖模型与长度） | 0 ms | 0 | 清洗解析 + 严格 Schema + 业务规则 + 重试上限 |
| JSON Mode | 中（语法稳，字段名/类型仍漂移） | 0 ms | 极低 | `stop_reason` + 严格 Schema + 业务规则 |
| 约束解码（FSM / CFG 掩码） | 极低（受限于支持的 Schema 子集） | 首次冷启动百毫秒–数秒（之后缓存） | 亚毫秒级（预建词表状态索引） | `stop_reason`（截断/拒答）+ 跨字段业务不变量 + 幻觉值校验 |

- **Schema 复杂度经验边界**：单次结构化抽取建议控制在 **≤ 3 层嵌套、≤ 15–20 个字段**，且 `max_tokens` 扩容上限通常不超过初始预算的 **4×**；字段过多或需复杂推演时，拆成“自由思考 → 结构化投影”两步法或分块抽取，可显著降低截断与字段编造风险。

## 常见误区

- **把 JSON 模式等同于 schema 保证**：JSON 模式只保证语法合法，字段名和类型仍可能出错。
- **认为结构化输出等于内容正确**：没有对字段值做业务校验，也没有评测字段准确率。
- **所有字段都设为必填**：信息缺失时逼模型编造。
- **结论字段放在最前面**：失去“先推理后结论”的好处。
- **无限重试**：没有重试上限和兜底路径，一个坏样本就能拖垮延迟和成本。
- **用正则从自由文本中“抠” JSON 作为主方案**：在有原生支持时仍然依赖脆弱的后处理。

## 面试视角

- 高频问法：
  - “怎么让 LLM 稳定输出 JSON？有哪些方法，可靠性分别如何？”（→ `q.prompt.0006`）
  - “约束解码的原理是什么？它能保证什么、不能保证什么？”（→ `q.prompt.0007`）
  - “设计一个从合同中抽取字段的管线，schema、校验和失败处理怎么做？”（→ `q.prompt.0008`）
  - “实战编码：如何实现避开 Python `bool/int` 陷阱的严格 Schema 校验器，以及按 `refusal → max_tokens → syntax → schema/business` 分型的定向修复循环？”（→ `q.prompt.0014`）
- 回答框架：**为什么需要 → 方法谱系与各自保证 → 约束解码原理（logits 屏蔽）→ 格式 ≠ 语义 → schema 设计（可空、枚举、字段顺序）→ 校验、重试与兜底 → 评测指标**

## 动手

- **实验 `ex.prompt.schema-repair-loop`**（`exercises/prompt/schema-repair-loop/`，约 50 分钟）：用纯 Python 标准库从零实现严格 JSON Schema 子集校验器（处理 Python `bool` 继承 `int` 陷阱与跨字段业务校验）、4 类异常（`REFUSAL` / `TRUNCATED` / `SYNTAX_ERROR` / `SCHEMA_OR_SEMANTIC_ERROR`）优先级分型，以及含截断自动扩预算、字段路径定向错误回填与兜底路径的完整修复循环；运行 `python3 -m unittest discover -s tests -t .`（21 个测试）与 `python3 demo.py` 验收。
- **延伸练习**：用 Pydantic 定义一个含枚举和可空字段的 schema，分别用“纯提示词”和“原生结构化输出”在真实 API 上各跑 50 次，统计解析成功率、重试率与字段级准确率。

## 参考来源

- [OpenAI Cookbook：Structured Outputs Intro](https://github.com/openai/openai-cookbook) — `src.openai-cookbook`（原生结构化输出的用法示例）
- [Anthropic Courses：Formatting Output 章节](https://github.com/anthropics/courses) — `src.anthropic-courses`（用标签约束输出、预填充）
- [Efficient Guided Generation for Large Language Models](https://arxiv.org/abs/2307.09702) — `src.paper-guided-generation`（基于有限状态机的约束生成）
- [Outlines](https://github.com/dottxt-ai/outlines) — `src.outlines`（结构化生成的开源实现）
- [Let Me Speak Freely?](https://arxiv.org/abs/2408.02442) — `src.paper-format-restrictions`（格式约束对推理表现的影响，结论有争议）
- [Say What You Mean: A Response to 'Let Me Speak Freely'](https://blog.dottxt.ai/say-what-you-mean.html) — `src.dottxt-say-what-you-mean`（Outlines 团队的反驳，注意其利益相关）
