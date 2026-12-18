---
id: llm.tokenization
title: 分词与 Token
level: L1
prerequisites: []
tags: [tokenizer, bpe, byte-level-bpe, wordpiece, sentencepiece, token-count, chat-template]
interview_weight: medium
sources:
  - id: src.paper-bpe
  - id: src.paper-sentencepiece
  - id: src.hf-llm-course-tokenizers
  - id: src.minbpe
  - id: src.tiktoken
related_questions: [q.llm.0001, q.llm.0002]
related_exercises: []
status: reviewed
updated: 2026-11-17
---

## TL;DR

分词器（tokenizer）把文本切成一串 **token**，再映射成固定词表中的整数 ID；模型只看得到这些 ID，输出时再把 ID 还原成文本。现代 LLM 普遍使用 **子词（subword）分词**，以 BPE 及其字节级变体为主。Token 是模型输入输出、上下文长度、计费和延迟的基本单位。

## 为什么需要它

神经网络只能处理数字，文本必须先离散化。切分粒度有三种选择：

| 粒度 | 优点 | 问题 |
|---|---|---|
| 按词 | 序列短，单位有语义 | 词表巨大；新词、拼写错误、罕见词变成未登录词（OOV）；中文还需要先分词 |
| 按字符 / 字节 | 词表很小，不存在 OOV | 序列很长，注意力计算随长度平方增长；单个字符携带的语义少 |
| **子词** | 常见词是一个 token，罕见词拆成几个片段，任何字符串都能表示 | 切分结果不直观，带来一系列工程“怪现象” |

子词分词在“词表大小”和“序列长度”之间取得了平衡，因此成为主流。

## 核心原理

**分词流水线**：规范化（如 Unicode 归一化）→ 预分词（按空格、标点或正则切成粗粒度片段）→ 子词模型切分 → 后处理（加入 BOS/EOS 等特殊 token）→ 输出 ID。解码时反向执行。

**BPE（Byte Pair Encoding）训练**：从最小单位（字符或字节）出发，反复把语料中**出现频率最高的相邻对**合并成一个新符号，直到词表达到预设大小。训练得到的是一张**有序的合并规则表**。编码新文本时，按规则的先后顺序依次应用合并。

```python
def train_bpe(corpus_tokens, vocab_size):
    vocab = set(base_symbols)              # 字节级 BPE：256 个字节
    merges = []
    while len(vocab) < vocab_size:
        pairs = count_adjacent_pairs(corpus_tokens)
        best = max(pairs, key=pairs.get)   # 频率最高的相邻对
        corpus_tokens = merge(corpus_tokens, best)
        merges.append(best)                # 合并顺序就是编码时的优先级
        vocab.add(best[0] + best[1])
    return vocab, merges
```

**字节级 BPE（byte-level BPE）**：GPT-2 引入并被广泛采用。它以 256 个字节而不是 Unicode 字符作为基础符号，所以任何 UTF-8 文本都能编码，彻底消除 OOV。代价是一个汉字通常占 3 个 UTF-8 字节，如果词表里没有包含它的合并结果，就可能被拆成多个 token。

分词器是在模型训练**之前**用统计方法单独“训练”好的，之后固定不变；它不参与梯度下降。

## 关键细节与变体

- **WordPiece**（BERT 使用）：同样是自底向上合并，但不是选频率最高的对，而是选合并后最能提升语料似然的对；词内后续片段用 `##` 前缀标记。
- **Unigram 语言模型**：反方向做法，从一个很大的候选词表出发，逐步删除对语料似然影响最小的片段；一段文本可以有多种切分，支持训练时随机采样切分（子词正则化）。
- **SentencePiece**：一个分词工具库，支持 BPE 和 Unigram。它把输入当作原始字符流，空格也编码成普通符号（`▁`），不依赖按空格预分词，因此对中文、日文等没有空格的语言更友好。
- **词表大小的权衡**：词表越大，同样的文本 token 数越少（更省上下文和计算），但嵌入矩阵和输出层越大，罕见 token 训练得也不充分。截至 2026 年，主流模型的词表从几万到二十多万不等。
- **特殊 token 与对话模板**：BOS/EOS、填充符、对话中区分 system/user/assistant 的标记，都是特殊 token。每个模型的**对话模板（chat template）**不同，推理和微调时用错模板会明显降低效果（见 `llm.sft`）。
- **空格与大小写**：在字节级 BPE 中，`hello`、` hello`（带前导空格）、`Hello` 往往是不同的 token。
- **数字**：有的分词器把数字逐位切分，有的按若干位一组切分，这会影响模型做算术和比较数字的表现。
- **训练不足的 token**：个别 token 在分词器的训练语料中出现过，但在模型训练数据中极少出现，模型遇到它们时可能产生异常输出。

## 工程实践与权衡

| 场景 | 做法 |
|---|---|
| 统计 token 数 | 用**目标模型自己的分词器**计数（OpenAI 模型可用 tiktoken，开源模型用其自带 tokenizer，部分厂商提供计数接口）；“字符数 ÷ 某个系数”只能做粗估 |
| 上下文预算 | 输入 token + 输出 token 不能超过上下文窗口；为输出预留 `max_tokens`，超长输入按 token 而不是字符截断 |
| 成本与延迟 | 按输入、输出 token 分别计费；输出 token 是逐个生成的，往往决定总延迟 |
| 多语言成本 | 同样的意思，不同语言的 token 数可能差别很大，取决于分词器训练语料的语言分布；做成本预算时要用真实语料实测 |
| 流式输出 | 一个多字节字符可能跨多个 token，单个 token 解码出来可能是不完整的字节，流式拼接时要缓冲到字符边界再输出 |
| 字符级任务 | 数字母、反转字符串、按字数截断等任务，模型看到的是 token 而不是字符，容易出错 → 交给代码或工具完成 |
| 切换模型 | 换模型等于换分词器：token 数、费用、上下文是否放得下都要重新评估；LoRA 等适配器也和分词器绑定 |

## 常见误区

- **“1 个 token = 1 个单词 / 1 个汉字”**：两者没有固定对应关系，取决于分词器和具体文本。
- **“不同模型的 token 数一样”**：分词器不同，同一段文本的 token 数可能差别明显。
- **“分词器和模型一起通过梯度下降训练”**：分词器是预先用统计方法构建的，训练模型时固定不变。
- **“模型能看到每个字母”**：模型看到的是 token ID，拼写信息只能间接学到。
- **“往词表里加几个新 token 就能用”**：新增 token 需要扩展嵌入矩阵和输出层，并且要训练，否则新 token 的向量没有意义。

## 面试视角

- 高频问法：“什么是 token？BPE 是怎么工作的？为什么不按字或按词切？”（→ `q.llm.0001`）
- 高频问法：“为什么模型数不清单词里有几个字母？中文和英文的 token 成本为什么不同？工程上怎么处理？”（→ `q.llm.0002`）
- 回答框架：**为什么要子词（词表 vs 序列长度）→ BPE 训练与编码过程 → 字节级 BPE 解决 OOV → 其他算法（WordPiece、Unigram、SentencePiece）→ token 带来的工程影响（计数、上下文、成本、流式、字符级任务、换模型）**。

## 动手

暂无实验。最小练习：用 tiktoken 或任一开源模型的 tokenizer，观察中英文、数字、带前导空格的单词分别被切成什么。

```python
import tiktoken
enc = tiktoken.get_encoding("cl100k_base")
for text in ["hello", " hello", "Hello", "strawberry", "12345678", "大语言模型"]:
    ids = enc.encode(text)
    print(repr(text), len(ids), [enc.decode_single_token_bytes(i) for i in ids])
```

进阶可以阅读 minbpe，自己实现一遍 BPE 的训练和编码。

## 参考来源

- [Neural Machine Translation of Rare Words with Subword Units](https://arxiv.org/abs/1508.07909) — `src.paper-bpe`（BPE 用于子词切分）
- [SentencePiece](https://arxiv.org/abs/1808.06226) — `src.paper-sentencepiece`（与语言无关的子词分词工具）
- [Hugging Face LLM Course 第 6 章](https://huggingface.co/learn/llm-course/chapter6/1) — `src.hf-llm-course-tokenizers`（分词流水线，BPE / WordPiece / Unigram 对比）
- [minbpe](https://github.com/karpathy/minbpe) — `src.minbpe`（BPE 的最小实现）
- [tiktoken](https://github.com/openai/tiktoken) — `src.tiktoken`（字节级 BPE 分词库）
