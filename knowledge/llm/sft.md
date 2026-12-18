---
id: llm.sft
title: 指令微调 SFT
level: L2
prerequisites: [llm.pretraining]
tags: [sft, instruction-tuning, fine-tuning, chat-template, loss-masking, catastrophic-forgetting]
interview_weight: medium
sources:
  - id: src.paper-instructgpt
  - id: src.paper-flan
  - id: src.paper-lima
  - id: src.paper-self-instruct
  - id: src.paper-finetune-new-knowledge
  - id: src.paper-finetune-safety
  - id: src.llms-from-scratch
    path: ch07
related_questions: [q.llm.0005, q.llm.0006, q.llm.0013]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

监督微调（Supervised Fine-Tuning，SFT），也叫指令微调（instruction tuning），是在预训练好的基座模型上，用“指令/对话 → 期望回答”的样本继续训练，**损失通常只算在回答部分**。它让只会“续写文本”的基座模型学会遵循指令、按对话格式回答、保持特定风格和行为，通常是后训练（post-training）的第一步，之后再做偏好对齐（见 `llm.alignment`）。

## 为什么需要它

预训练模型学到了大量语言和世界知识，但它的目标只是“预测下一个 token”：你问它一个问题，它可能接着写出更多问题，而不是回答。SFT 用高质量的示范数据，教会模型“在这种格式的输入下，应该给出这样的输出”。

几项代表性工作说明了 SFT 的作用：

- **InstructGPT**：经典后训练流程是“SFT → 训练奖励模型 → 强化学习”，SFT 为后续阶段提供一个会遵循指令的起点。
- **FLAN**：把大量 NLP 任务改写成自然语言指令后微调，模型在没见过的任务上的零样本表现明显提升。
- **LIMA**：只用约 1000 条精心挑选的样本做 SFT，就获得了很强的指令遵循能力，作者据此认为模型的知识几乎都来自预训练，SFT 主要教会输出的格式和风格。

## 核心原理

```mermaid
flowchart LR
  P["预训练<br/>海量无标注文本"] --> B["基座模型"]
  B --> S["SFT<br/>指令-回答示范数据"]
  S --> A["偏好对齐<br/>RLHF / DPO 等"]
  A --> D["对话模型"]
```

**数据形式**：一条样本通常是多轮消息（system / user / assistant），训练前用该模型的**对话模板（chat template）**渲染成一个 token 序列，模板中的特殊 token 用来区分角色和轮次（见 `llm.tokenization`）。

**训练目标**：与预训练相同，仍是逐 token 的交叉熵损失。区别在于数据分布，以及**损失掩码（loss masking）**：系统提示和用户输入部分的标签设为忽略值，只让模型学习生成助手的回答。

```python
def build_example(messages, tokenizer):
    input_ids, labels = [], []
    for msg in messages:
        ids = tokenizer.encode(render_turn(msg))   # 按模型自己的对话模板渲染
        input_ids += ids
        if msg["role"] == "assistant":
            labels += ids                          # 回答部分参与损失（包括轮次结束 token；角色头通常也可掩掉）
        else:
            labels += [-100] * len(ids)            # -100：PyTorch 交叉熵默认忽略的标签
    return input_ids, labels
```

回答末尾的结束 token 一定要计入损失，否则模型学不会“该停的时候停”。

**典型流程**：选基座模型 → 准备和清洗数据 → 按模板渲染并做掩码 → 选择全参微调或参数高效微调（见 `llm.peft`）→ 训练少量轮次 → 在任务评测集和通用能力评测集上验证 → 部署时使用与训练一致的模板。

## 关键细节与变体

- **数据来源**：人工编写；从现有业务数据（工单、客服记录）转换；用更强的模型生成（需遵守其使用条款）；Self-Instruct 一类方法从少量种子任务出发让模型自己扩充指令数据；对模型自己的多个采样结果打分筛选后再训练（拒绝采样微调）。
- **质量优先于数量**：多样性、正确性、格式一致性比条数更重要。去重、过滤错误答案、平衡各类任务的比例，是数据工作的主要内容。
- **多轮对话**：常见做法是让每一轮助手回答都参与损失，一条多轮样本就能提供多处监督信号；也有只训练最后一轮回答的做法。无论哪种，前面的轮次都作为上下文参与计算。
- **序列打包（packing）**：把多条短样本拼进同一个训练序列以提高利用率；需要注意样本之间是否会互相“看见”，以及掩码和位置编号是否正确处理。
- **SFT 与继续预训练（continued pretraining）**：要让模型吸收大量领域文本（如整个代码库、专业文献），通常先做继续预训练；SFT 更适合教行为、格式和任务模式。
- **SFT 与偏好对齐**：SFT 只告诉模型“好的回答长什么样”；偏好对齐利用“A 比 B 好”的比较信号，进一步优化有用性和安全性。

## 工程实践与权衡

**先判断要不要微调**：

| 需求 | 优先方案 |
|---|---|
| 让模型知道最新的、经常变化的业务知识，并能给出引用 | RAG（见 `rag.overview`） |
| 稳定的输出格式、固定的风格语气、特定任务的行为模式 | 先尝试提示词和少样本示例；不够稳定或提示词过长、成本过高时再做 SFT |
| 用小模型替代大模型以降低成本和延迟 | SFT（常用大模型的输出作为训练数据进行蒸馏） |
| 提示词无法表达的复杂判断标准 | 准备足够的标注数据做 SFT，并建立评测集 |

**常见风险与对策**：

- **灾难性遗忘（catastrophic forgetting）**：在窄领域数据上训练后，通用能力下降。对策：混入一部分通用指令数据、降低学习率、减少训练轮数、使用 LoRA，并在通用评测集上做回归测试。
- **用 SFT 灌输新事实有风险**：有研究在可控实验中发现，模型通过微调学习新事实的速度明显慢于学习与已有知识一致的样本；而这些新知识样本一旦被学会，模型的幻觉倾向会随之上升。需要事实准确性的场景，优先用 RAG 提供知识。
- **安全对齐被削弱**：有研究表明，即便使用良性的常见数据集微调，已经对齐的模型的安全性也可能下降，少量恶意构造的样本则可以显著破坏安全护栏。微调后需要重新做安全评测。
- **过拟合**：训练损失持续下降不代表模型变好，要看留出集上的损失和实际生成结果，必要时人工抽检。
- **模板不一致**：训练与推理使用的对话模板或特殊 token 不一致，是效果异常下降的常见原因。
- **结束 token 被误掩码**：一个常见 bug 是把 pad_token 设成与 eos_token 相同，再把所有 pad 位置的标签设为忽略值，结果真正的结束 token 也被忽略，模型学不会停止。

## 常见误区

- **“想让模型懂我们的业务知识，就拿文档做 SFT”**：知识频繁变化、需要可追溯引用时应该优先用 RAG；SFT 更擅长改变行为和格式。
- **“数据越多越好”**：低质量、风格不一致的数据会直接把模型带偏；少量高质量数据往往更有效。
- **“损失应该在整个序列上计算”**：默认做法是只在回答部分计算损失，否则模型也在学习模仿用户的提问。
- **“训练损失低就是训练成功”**：必须结合留出集和任务评测判断。
- **“SFT 之后模型就安全、对齐了”**：SFT 不能替代偏好对齐和安全评测，甚至可能削弱原有的安全行为。

## 面试视角

- 高频问法：“什么是 SFT？训练数据长什么样？损失怎么计算？和预训练有什么区别？”（→ `q.llm.0005`）
- 高频问法：“业务方想用几千条客服对话微调模型，让它‘懂业务’，你怎么评估这个方案？”（→ `q.llm.0006`）
- 算法岗常见：“SFT 后模型不会停止、模仿用户口吻、开启 packing 后掉点，分别是什么原因？”（→ `q.llm.0013`）
- 回答框架：**定位（后训练第一步）→ 数据格式与对话模板 → 损失掩码 → 与预训练、偏好对齐的区别 → 何时该用、何时不该用（对比提示词、RAG）→ 风险（遗忘、幻觉、安全）与评测**。

## 动手

暂无实验。推荐阅读 *Build a Large Language Model From Scratch* 仓库的第 7 章（`ch07`，指令微调），重点看数据如何按模板格式化、如何构造掩码标签、以及如何评估微调后的输出。

## 参考来源

- [Training language models to follow instructions with human feedback](https://arxiv.org/abs/2203.02155) — `src.paper-instructgpt`（SFT 在后训练流程中的位置）
- [Finetuned Language Models Are Zero-Shot Learners](https://arxiv.org/abs/2109.01652) — `src.paper-flan`（多任务指令微调带来零样本泛化）
- [LIMA: Less Is More for Alignment](https://arxiv.org/abs/2305.11206) — `src.paper-lima`（数据质量与“表层对齐”观点）
- [Self-Instruct](https://arxiv.org/abs/2212.10560) — `src.paper-self-instruct`（用模型自己生成指令数据）
- [Does Fine-Tuning LLMs on New Knowledge Encourage Hallucinations?](https://arxiv.org/abs/2405.05904) — `src.paper-finetune-new-knowledge`（微调新知识与幻觉）
- [Fine-tuning Aligned Language Models Compromises Safety](https://arxiv.org/abs/2310.03693) — `src.paper-finetune-safety`（微调对安全对齐的影响）
- [Build a Large Language Model From Scratch](https://github.com/rasbt/LLMs-from-scratch) — `src.llms-from-scratch`（第 7 章指令微调实现）
