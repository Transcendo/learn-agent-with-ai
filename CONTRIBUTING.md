# 贡献指南

**简体中文** · [English](CONTRIBUTING.en.md)

欢迎补充知识点、题目、实验和素材。仓库的设计见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)，字段规范见 [docs/CONTENT_SPEC.md](docs/CONTENT_SPEC.md)。

## 环境

只需要 Python 3.9+，不需要安装任何依赖。

```bash
python3 tools/lal.py coverage --todo --limit 20
```

上面的命令会按岗位权重和学习路径顺序，列出最需要补的主题。

## 贡献内容

**方式一：让 Agent 帮你提炼（推荐）**

在仓库中启动 Claude Code，运行：

```text
/ingest <素材 URL> --topics <主题ID>
/ingest --plan
```

`--plan` 会根据覆盖率和学习者反馈的缺口，推荐最值得补的主题和素材。Agent 会先给出收录计划，确认后再起草，并通过 `lal.py lint` 校验与 A/B 级信源核对。

**方式二：手写**

1. 主题 ID 必须先在 `curriculum/taxonomy.yaml` 中登记。
2. 从 `templates/` 复制模板：
   - 知识点 → `knowledge/<domain>/<topic>.md`
   - 题目 → `questions/<domain>/<nnnn>-<slug>.md`，编号在该领域内递增
   - 实验 → `exercises/<domain>/<slug>/`
3. 引用的素材必须登记在 `sources/*.yaml` 中，并遵守许可证策略：未声明许可的素材只能写自己的总结并附链接。

## 质量要求

- **准确优先**：不编造数据、基准结果和引文；不确定的内容宁可不写。
- **用自己的话**：不复制外部素材原文。
- **题目**：rubric 权重合计为 10，追问链至少 2 条，常见错误至少 1 条。参考要点要具体到面试官能据此打分。
- **准入与勘误**：内容由 AI 撰写后，须经独立上下文的 AI 审阅子代理对照 A/B 级信源完成事实核查，并满足 `lal.py lint` 0 错误、实验 `verify-exercises` 全部通过，才能标为 `status: reviewed`。发现事实偏差或过时内容，欢迎提 `content-fix` Issue 或直接发 PR。

## 翻译

仓库默认中文，英文译文与原文放在同一目录：`knowledge/<领域>/<主题>.en.md`、`questions/<领域>/<编号>-<slug>.en.md`、`exercises/<领域>/<slug>/README.en.md`。

1. 从 `templates/note.en.md` 或 `templates/question.en.md` 复制译文模板，字段与章节名见 [docs/CONTENT_SPEC.md](docs/CONTENT_SPEC.md) 的译文一节。
2. 忠实翻译：保留所有 ID、代码、命令、链接、表格和数字；题目译文的 rubric 行数与权重必须与原文一致。
3. 翻译完成后运行 `python3 tools/lal.py i18n --stamp <译文路径>`，记录原文指纹。原文之后被修改时，`lint` 会提示译文已过期。
4. `python3 tools/lal.py i18n --missing` 列出还没有译文的内容。

## 提交前检查

```bash
python3 tools/lal.py lint
```

```bash
python3 -m unittest discover -s tools -p "test_*.py"
```

```bash
python3 tools/lal.py verify-exercises
```

CI 会在每个 PR 上运行同样的检查。

## 修改工具或流程

- `tools/lal.py` 只能使用 Python 标准库，并兼容 3.9。修改后补充 `tools/test_lal.py` 中的测试。
- 修改 `playbooks/` 时注意各模式之间的一致性，公共约定统一写在 `playbooks/_shared.md`。
- 不要提交 `learner/` 下的任何个人数据（已在 `.gitignore` 中排除）。
- README 中的图片由 `python3 docs/assets/build_assets.py` 用本机 Chrome 渲染生成，修改文案、数字或配色请改脚本后重新运行，不要直接改 PNG。内容数量变化时，记得同步 README 和配图里的数字。

## 许可

提交即表示你同意代码按 MIT、内容按 CC BY-SA 4.0 发布，见 [LICENSE](LICENSE) 和 [LICENSE-CONTENT.md](LICENSE-CONTENT.md)。
