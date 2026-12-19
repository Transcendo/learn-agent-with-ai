---
name: ingest
description: 收录模式（维护者）。把外部素材（GitHub 仓库、文章、文档、论文）登记、拉取，并提炼成符合规范的知识点和题目草稿。用户说“收录 / 加到知识库 / 同步素材”时使用。 Also use for “ingest this link / add X to the knowledge base / sync sources”.
argument-hint: "<url | source-id> [--topics a.b,c.d] | --plan | --sync"
disable-model-invocation: true
---

完整读取 `playbooks/ingest.md`，然后严格按其步骤执行。映射阶段使用 `curator` 子代理。不要自动提交。

用户参数：$ARGUMENTS
