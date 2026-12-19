---
id: q.<domain>.<nnnn>         # 与中文原文相同（same ID as the Chinese source）
lang: en
title: <Short English title>
source_digest: <auto>         # 不要手填：译完后运行 python3 tools/lal.py i18n --stamp <本文件路径>
translated: YYYY-MM-DD        # 同上，由 --stamp 写入
---

<!--
译文模板：放在中文原文旁边，命名为 questions/<domain>/<nnnn>-<slug>.en.md。
topics、type、difficulty、roles 等元数据一律继承原文，不要在这里重复。
Rubric 的行数和每行权重必须与原文完全一致（lint 会逐行比对）；评分仍以中文原文的 rubric 为准。
规范见 docs/CONTENT_SPEC.md §7。
-->

## Question

<The interviewer's exact words. Only this section is shown in interview mode>

## What it tests

## Key points

1. …

## Rubric

| # | Point | Weight |
|---|---|---|
| 1 | … | 4 |
| 2 | … | 3 |
| 3 | … | 3 |

> Weights must match the Chinese source row by row and sum to 10.

## Follow-ups

1. **Follow-up**: …
   - **Deep-water scoring point**: …
   - **Fake-answer warning**: …
2. **Follow-up**: …
   - **Deep-water scoring point**: …
   - **Fake-answer warning**: …

## Common mistakes

- …
