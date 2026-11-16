# exercises/ — 动手实验

每个实验是一个目录 `exercises/<domain>/<slug>/`，结构与字段见 `docs/CONTENT_SPEC.md` §3，模板见 `templates/exercise/`。

Agent 在学习模式第 5 步或编码面试中使用实验：把 `starter/` 复制到 `learner/workspace/<exercise-id>/`，在副本中引导作答，然后运行 `tests/` 判定结果。

## 规划中（P1）

| ID | 内容 | 主题 |
|---|---|---|
| `ex.agent.mini-loop` | 用不到 100 行代码实现带两个工具的最小 Agent 循环（含步数上限和错误回填） | agent.loop, agent.tool-use |
| `ex.rag.naive-to-hybrid` | 从朴素向量检索升级到混合检索 + 重排序，并用小评测集对比效果 | rag.retrieval, rag.rerank, rag.evaluation |
