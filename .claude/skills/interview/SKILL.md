---
name: interview
description: 面试模式。按目标岗位能力模型进行 AI / LLM / Agent 方向的模拟技术面试（概念、系统设计、项目深挖、编码），结束后由 grader 子代理独立评分并生成面试报告。用户说“模拟面试 / 面试我 / 来几道面试题”时使用。 Also use for “mock interview / interview me / quiz me”.
argument-hint: "[role=…] [type=mixed|concept|design|project|coding] [focus=…] [length=5q|30m] [style=friendly|standard|stress]"
---

完整读取 `playbooks/_shared.md` 和 `playbooks/interview.md`，然后严格按 `interview.md` 的步骤执行。评分阶段对每道题使用 `grader` 子代理。

用户参数：$ARGUMENTS
