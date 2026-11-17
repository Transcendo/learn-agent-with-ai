# exercises/ — 动手实验

每个实验是一个目录 `exercises/<domain>/<slug>/`，结构与字段见 `docs/CONTENT_SPEC.md` §3，模板见 `templates/exercise/`。所有实验只依赖 Python 3.9+ 标准库。

| ID | 内容 | 主题 | 难度 / 时长 |
|---|---|---|---|
| `ex.agent.mini-loop` | 针对脚本化的假模型实现最小 Agent 循环：工具调用、结果回填、并行调用、错误回填、步数上限 | agent.loop, agent.tool-use | 2 / 45 分钟 |
| `ex.rag.naive-to-hybrid` | 在内置语料上实现 BM25、玩具版稠密检索和 RRF 融合，用 recall@k 对比三种方案 | rag.retrieval, rag.evaluation | 3 / 60 分钟 |
| `ex.agent.mini-tool-server` | MCP 风格的极简 JSON-RPC 工具服务器：工具发现、参数校验、工具级与协议级错误 | agent.mcp, agent.tool-use | 3 / 60 分钟 |
| `ex.prompt.injection-defense` | 为一个会被注入的假邮件助手加上内容标记、工具策略和污染追踪三层防御 | prompt.injection, agent.safety | 3 / 60 分钟 |
| `ex.eval.judge-agreement` | 计算评委与人工的一致率、Cohen's kappa、位置偏差，并实现交换顺序去偏 | eval.llm-as-judge, eval.llm-eval | 2 / 45 分钟 |

## 怎么做

**在 Claude Code 中**：`/learn agent.loop` 或 `/learn rag.retrieval`，学完后导师会询问是否做实验，并把起始代码复制到 `learner/workspace/<实验ID>/`。

**自己动手**：

```bash
mkdir -p learner/workspace/ex.agent.mini-loop && cp -R exercises/agent/mini-loop/starter/. exercises/agent/mini-loop/tests learner/workspace/ex.agent.mini-loop/
```

```bash
cd learner/workspace/ex.agent.mini-loop && python3 -m unittest discover -s tests -t .
```

`solution/` 是参考答案，建议做完再看。

## 维护

```bash
python3 tools/lal.py verify-exercises
```

这条命令会检查每个实验：参考答案必须通过全部测试，起始代码必须不通过。CI 中也会运行。修改 `naive-to-hybrid/*/corpus.py` 后务必重新验证，有两条查询的区分优势很小。
