---
id: basics.ml-fundamentals
title: 机器学习基本概念
level: L1
prerequisites: []
tags: [supervised-learning, self-supervised, train-val-test, bias-variance, overfitting, regularization, precision, recall, f1, auc, data-leakage, cross-validation]
interview_weight: medium
sources:
  - id: src.d2l-zh
  - id: src.google-ml-crash-course
  - id: src.sklearn-model-evaluation
  - id: src.sklearn-cross-validation
  - id: src.sklearn-common-pitfalls
related_questions: [q.basics.0020, q.basics.0021]
related_exercises: []
status: reviewed
updated: 2026-11-18
---

## TL;DR

机器学习（machine learning）是从数据中学出一个函数，让它在**没见过的数据**上也能做出好的预测。核心问题始终是**泛化**：用训练集学、验证集调、测试集报告；在欠拟合与过拟合之间找平衡；选对评估指标；防止数据泄漏让结果虚高。这些概念同样适用于 LLM 时代：训练路由分类器、做护栏模型、搭评测集、读微调曲线，都离不开它们。

## 为什么需要它

- LLM 应用里仍有大量“经典 ML”任务：意图分类、路由、内容审核、重排序、召回评估，指标和陷阱与传统 ML 完全一样。
- 评测本身就是 ML 方法论：评测集为什么要隔离、为什么样本少时结论不可靠、准确率为什么会误导，都来自这里（见 `eval.llm-eval`）。
- 理解预训练（自监督）、微调（监督）、对齐（偏好学习）的区别，前提是分清几种学习范式。

## 核心原理

### 1. 学习范式

| 范式 | 训练信号 | 例子 |
|---|---|---|
| 监督学习（supervised） | 人工标注的输入-标签对 | 分类、回归、SFT |
| 无监督学习（unsupervised） | 无标签，只找数据内部结构 | 聚类、降维 |
| 自监督学习（self-supervised） | 从数据本身构造标签 | 预测下一个 token（LLM 预训练）、掩码预测、对比学习（Embedding） |
| 强化学习（reinforcement） | 与环境交互得到的奖励 | RLHF、Agent 策略优化 |

自监督让模型可以利用海量无标注文本，这是大模型路线的基础（见 `llm.pretraining`）。

### 2. 数据划分

- **训练集**：用来拟合参数。
- **验证集**：用来选超参数、选模型、做早停。反复在验证集上调，它也会被“用掉”，结果偏乐观。
- **测试集**：只在最后用一次，报告泛化性能。
- **交叉验证（cross-validation）**：数据少时，把数据分成 k 份轮流做验证，得到更稳定的估计。
- 划分方式要符合使用场景：有时间顺序的数据按时间切；同一用户、同一文档的样本要整组划到同一边。

### 3. 偏差-方差与拟合

```text
期望误差 ≈ 偏差² + 方差 + 不可约噪声
偏差（bias）：模型太简单，系统性地学不到规律 → 欠拟合
方差（variance）：模型对训练数据的小变化太敏感 → 过拟合
```

```mermaid
flowchart LR
  A["训练误差高<br/>验证误差高"] -->|"欠拟合：加容量、加特征、训更久"| B["训练误差低<br/>验证误差低"]
  C["训练误差低<br/>验证误差高"] -->|"过拟合：加数据、正则化、早停、减容量"| B
```

如何从损失曲线判断这些情况，见 `basics.neural-networks` 的“工程实践”一节。

### 4. 正则化

正则化（regularization）是限制模型去“背”训练数据的手段：L2 正则 / 权重衰减（惩罚大权重）、L1 正则（倾向产生稀疏权重）、Dropout、早停、数据增强、增加数据量、减少可训练参数（如 LoRA）。

## 关键细节与变体

### 分类指标

以二分类为例，先看混淆矩阵：TP（预测正、实际正）、FP（预测正、实际负）、FN（预测负、实际正）、TN。

```text
准确率 accuracy  = (TP + TN) / 全部
精确率 precision = TP / (TP + FP)      预测为正的里面有多少是真的
召回率 recall    = TP / (TP + FN)      真正的正例找回了多少
F1               = 2 · P · R / (P + R)  精确率与召回率的调和平均
```

- **类别不平衡时准确率会误导**：正例只占 1% 时，全部预测为负也有 99% 的准确率。
- **阈值决定 P 与 R 的取舍**：调高阈值，精确率通常上升、召回率下降。按业务代价选阈值：审核漏放代价大就重召回，误拦代价大就重精确。
- **ROC AUC**：在所有阈值下 TPR（召回率）对 FPR 的曲线下面积，可以理解为“随机取一个正例和一个负例，模型给正例打分更高的概率”，与阈值无关。
- **PR AUC / 平均精确率**：正例很少时，PR 曲线比 ROC 更能反映模型在正例上的表现。
- **多分类**：macro 平均（各类平等）与 micro 平均（各样本平等）结论可能不同，小类别表现要单独看。
- **回归**：MAE、MSE / RMSE；**排序与检索**：Recall@k、MRR、NDCG（见 `rag.evaluation`）。

### 数据泄漏（data leakage）

训练或调参时用到了预测时拿不到的信息，导致离线指标虚高、上线后崩塌。常见形式：

- **目标泄漏**：特征里含有标签的“影子”，例如用“退款完成时间”预测“是否会退款”。
- **预处理泄漏**：在全量数据上做标准化、特征选择或词表构建，再切分训练和测试。正确做法是只在训练集上拟合预处理，再应用到验证 / 测试集（scikit-learn 的 Pipeline 可以避免这类错误）。
- **划分泄漏**：重复或近似重复的样本、同一用户或同一文档的样本同时出现在训练集和测试集。
- **时间泄漏**：用未来的数据预测过去。
- **LLM 场景的对应物**：评测题进了微调数据或 few-shot 示例；基准题出现在预训练语料中（数据污染，见 `eval.benchmarks`）。

## 工程实践与权衡

- **先有基线**：多数类、关键词规则、逻辑回归，或者零样本 LLM。没有基线，就无法判断复杂模型值不值得。
- **指标先于模型**：先和业务方确定什么错误代价更大，再选指标和阈值。
- **样本量决定结论的可信度**：测试集只有几十条时，几个百分点的差异可能只是噪声；报告置信区间或做多次划分。
- **按切片看**：整体指标好，不代表每个类别、每种用户、每类输入都好。
- **验证集被“调过”就要换新**：长期迭代时保留一份很少动用的测试集，并定期补充新数据。

## 常见误区

- **“准确率高就是好模型”**：不平衡数据上可能毫无意义。
- **“在测试集上调参”**：测试集变成了验证集，报告的结果偏乐观。
- **“先在全量数据上做预处理再切分”**：典型的数据泄漏。
- **“AUC 高就可以直接上线”**：AUC 不告诉你选哪个阈值，也不反映概率是否校准。
- **“自监督就是无监督”**：自监督有明确的预测目标和损失，只是标签来自数据本身。
- **“随机切分总是对的”**：有时间顺序或分组结构的数据，随机切分会泄漏。

## 面试视角

- 高频问法：“训练集、验证集、测试集分别做什么？什么是过拟合和欠拟合，怎么判断、怎么处理？”（→ `q.basics.0020`）
- 高频问法：“一个分类模型离线准确率 98%，上线后效果很差，可能是什么原因？你会看哪些指标？”（→ `q.basics.0021`）
- 回答框架：**泛化是目标 → 数据划分与用途 → 偏差-方差与拟合诊断 → 正则化手段 → 按业务代价选指标（P / R / F1 / AUC）→ 检查数据泄漏和分布差异**。应用岗要能把这些概念迁移到 LLM 评测和分类组件上。

## 动手

暂无实验。可以用 scikit-learn 在一个不平衡的二分类数据集上训练逻辑回归，分别输出准确率、精确率、召回率、F1、ROC AUC 和 PR AUC；再故意“先标准化后切分”，对比交叉验证分数的变化。

## 参考来源

- [《动手学深度学习》](https://zh.d2l.ai/) — `src.d2l-zh`（模型选择、欠拟合与过拟合、权重衰减）
- [Machine Learning Crash Course（Google）](https://developers.google.com/machine-learning/crash-course) — `src.google-ml-crash-course`（数据划分、分类指标、泛化）
- [Metrics and scoring（scikit-learn 文档）](https://scikit-learn.org/stable/modules/model_evaluation.html) — `src.sklearn-model-evaluation`（精确率、召回率、F1、ROC / PR 曲线）
- [Cross-validation（scikit-learn 文档）](https://scikit-learn.org/stable/modules/cross_validation.html) — `src.sklearn-cross-validation`（交叉验证与分组 / 时间序列划分）
- [Common pitfalls and recommended practices（scikit-learn 文档）](https://scikit-learn.org/stable/common_pitfalls.html) — `src.sklearn-common-pitfalls`（数据泄漏与预处理不一致）
