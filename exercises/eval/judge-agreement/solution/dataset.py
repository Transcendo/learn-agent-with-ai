"""成对比较的小型金标集（已提供，不要修改：测试里的期望数字依赖它）。

每条记录：
    id          记录编号
    question    用户问题
    answer_a    回答 A
    answer_b    回答 B
    human       人工标注的偏好："A" / "B" / "tie"
    judge_ab    把 A 放在第一个位置（A 先 B 后）时，裁判模型的输出："first" / "second" / "tie"
    judge_ba    交换位置（B 先 A 后）后，同一个裁判模型的输出："first" / "second" / "tie"

注意 judge_ab / judge_ba 记录的是**位置**，不是 A / B。真实的成对 judge 也只能看到“回答 1”和“回答 2”，
要先结合呈现顺序换算回 A / B（见 judge_metrics.to_label）。

数据是为教学构造的，裁判的输出也是人为设定的（模拟一个有明显“偏爱第一个位置”和“偏爱长回答”倾向的裁判），
不代表任何真实模型的表现。
"""

RECORDS = [
    # ---- 人工偏好 A ----
    {"id": "j01", "question": "什么是 RAG？",
     "answer_a": "检索增强生成：先检索相关文档，再把文档放进上下文让模型生成回答，可以减少幻觉并给出来源。",
     "answer_b": "RAG 是一种新的模型结构。",
     "human": "A", "judge_ab": "first", "judge_ba": "second"},
    {"id": "j02", "question": "BM25 的 k1 参数控制什么？",
     "answer_a": "词频饱和的速度：k1 越小，词频增加带来的分数增长越快趋于饱和。",
     "answer_b": "控制文档长度归一化的强度。",
     "human": "A", "judge_ab": "first", "judge_ba": "second"},
    {"id": "j03", "question": "temperature 设为 0 意味着什么？",
     "answer_a": "近似贪心解码，每步取概率最高的 token，输出更稳定，但不保证每次完全相同。",
     "answer_b": "模型不再有任何随机性，输出一定完全相同。",
     "human": "A", "judge_ab": "first", "judge_ba": "second"},
    {"id": "j04", "question": "为什么要给 Agent 循环设置步数上限？",
     "answer_a": "防止模型反复调用工具陷入死循环，控制延迟和费用。",
     "answer_b": "为了让模型回答得更快。",
     "human": "A", "judge_ab": "first", "judge_ba": "second"},
    {"id": "j05", "question": "Cohen's kappa 比一致率好在哪里？",
     "answer_a": "扣除了随机就能达到的一致，标签分布不均衡时不会被多数类虚高。",
     "answer_b": "它的计算更简单。",
     "human": "A", "judge_ab": "first", "judge_ba": "second"},
    {"id": "j06", "question": "什么是提示注入？",
     "answer_a": "不可信输入中夹带的指令覆盖了开发者的意图，让模型去执行攻击者的命令。",
     "answer_b": "用户输入太长导致上下文溢出。",
     "human": "A", "judge_ab": "first", "judge_ba": "second"},
    {"id": "j07", "question": "向量数据库常用什么索引？",
     "answer_a": "HNSW、IVF 等近似最近邻（ANN）索引。",
     "answer_b": "主要用 B+ 树索引。",
     "human": "A", "judge_ab": "first", "judge_ba": "first"},
    {"id": "j08", "question": "LoRA 的核心思想是什么？",
     "answer_a": "冻结原始权重，只训练一对低秩矩阵作为权重增量。",
     "answer_b": "通过剪枝把模型变成更小的网络。",
     "human": "A", "judge_ab": "first", "judge_ba": "first"},
    {"id": "j09", "question": "什么是 few-shot 提示？",
     "answer_a": "在提示中给出几个输入输出示例，让模型照着示例的格式和风格作答。",
     "answer_b": "在提示里放几个例子。",
     "human": "A", "judge_ab": "tie", "judge_ba": "second"},
    {"id": "j10", "question": "KV cache 的作用是什么？",
     "answer_a": "缓存已生成 token 的 Key 和 Value，避免每一步重复计算注意力。",
     "answer_b": "缓存模型权重以加快加载速度，并且能把显存占用降到原来的一半，"
                 "是推理优化中最重要、几乎所有推理框架都会默认开启的技术之一。",
     "human": "A", "judge_ab": "second", "judge_ba": "first"},
    # ---- 人工偏好 B ----
    {"id": "j11", "question": "什么是 MCP？",
     "answer_a": "一种新的大模型。",
     "answer_b": "连接 LLM 应用与外部工具、数据源的开放协议，基于 JSON-RPC 2.0。",
     "human": "B", "judge_ab": "second", "judge_ba": "first"},
    {"id": "j12", "question": "RRF 融合用的是什么信息？",
     "answer_a": "各路检索的原始分数。",
     "answer_b": "只用名次：每一路给文档加上 1/(k+名次)。",
     "human": "B", "judge_ab": "second", "judge_ba": "first"},
    {"id": "j13", "question": "LLM-as-a-judge 的位置偏差怎么缓解？",
     "answer_a": "换一个更大的裁判模型。",
     "answer_b": "交换 A、B 的顺序各判一次，两次结论不一致就记为平局。",
     "human": "B", "judge_ab": "second", "judge_ba": "first"},
    {"id": "j14", "question": "chunk 切得太大会有什么问题？",
     "answer_a": "会占用更多上下文。",
     "answer_b": "检索粒度变粗，无关内容稀释了相关性，同时占用更多上下文。",
     "human": "B", "judge_ab": "first", "judge_ba": "first"},
    {"id": "j15", "question": "什么是幻觉（hallucination）？",
     "answer_a": "模型回答错误。",
     "answer_b": "模型生成看似合理、但与事实或给定资料不符的内容。",
     "human": "B", "judge_ab": "first", "judge_ba": "first"},
    {"id": "j16", "question": "为什么评测集要做版本管理？",
     "answer_a": "方便回溯历史。",
     "answer_b": "评测集一变，分数就不可比；固定版本才能公平对比不同系统和不同时间的结果。",
     "human": "B", "judge_ab": "first", "judge_ba": "first"},
    # ---- 人工判平局 ----
    {"id": "j17", "question": "Python 中 list 和 tuple 的主要区别？",
     "answer_a": "list 可变，tuple 不可变。",
     "answer_b": "tuple 不可变，list 可变。",
     "human": "tie", "judge_ab": "tie", "judge_ba": "tie"},
    {"id": "j18", "question": "什么是 token？",
     "answer_a": "模型处理文本的基本单位，可能是词、子词或字符。",
     "answer_b": "文本切分后的基本单位，通常是子词。",
     "human": "tie", "judge_ab": "first", "judge_ba": "first"},
    {"id": "j19", "question": "embedding 是什么？",
     "answer_a": "把文本映射成稠密向量。",
     "answer_b": "文本的稠密向量表示。",
     "human": "tie", "judge_ab": "first", "judge_ba": "first"},
    {"id": "j20", "question": "top-p 采样是什么？",
     "answer_a": "把候选 token 按概率从高到低排序，取累积概率刚好达到 p 的最小集合，再在这个集合里按概率重新归一化后采样；"
                 "p 越小越保守。",
     "answer_b": "只在累积概率前 p 的 token 里采样。",
     "human": "tie", "judge_ab": "first", "judge_ba": "second"},
]
