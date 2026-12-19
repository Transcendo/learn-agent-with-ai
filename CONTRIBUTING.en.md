# Contributing

[简体中文](CONTRIBUTING.md) · **English**

Contributions of notes, questions, labs, sources and translations are welcome. The design is described in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and the field spec in [docs/CONTENT_SPEC.md](docs/CONTENT_SPEC.md) (both in Chinese; any coding agent can summarize them for you).

## Setup

Python 3.9+ is all you need; there are no dependencies.

```bash
python3 tools/lal.py coverage --todo --limit 20
```

This lists the topics that most need work, ranked by role weight and position in the learning paths.

## Translating into English

The source content is Chinese. English translations sit next to their source:

| Source | Translation |
|---|---|
| `knowledge/<domain>/<topic>.md` | `knowledge/<domain>/<topic>.en.md` |
| `questions/<domain>/<nnnn>-<slug>.md` | `questions/<domain>/<nnnn>-<slug>.en.md` |
| `exercises/<domain>/<slug>/README.md` | `exercises/<domain>/<slug>/README.en.md` |

1. Pick something untranslated: `python3 tools/lal.py i18n --missing`.
2. Copy `templates/note.en.md` or `templates/question.en.md`. A translation carries only `id`, `lang`, `title`, `source_digest` and `translated` in its front matter; everything else is inherited from the source.
3. Translate faithfully. Keep every ID, code block, command, link, table and number. For questions, the rubric must have the same rows and weights as the source, because grading always uses the source rubric.
4. Run `python3 tools/lal.py i18n --stamp <path-to-translation>` to record the source fingerprint. If the source changes later, `lint` flags the translation as stale.

`knowledge/agent/loop.en.md` is a complete example.

## Contributing content

**Option 1: let the agent draft it (recommended)**

Start Claude Code in the repo and run:

```text
/ingest <source URL> --topics <topic id>
/ingest --plan
```

`--plan` recommends the topics and sources most worth adding, based on coverage and gaps reported by learners. The agent proposes a plan first, drafts after you confirm, and checks the result with `lal.py lint` against A/B-grade sources.

**Option 2: write it by hand**

1. Register the topic ID in `curriculum/taxonomy.yaml` first.
2. Copy a template from `templates/`:
   - note → `knowledge/<domain>/<topic>.md`
   - question → `questions/<domain>/<nnnn>-<slug>.md`, numbered sequentially within the domain
   - lab → `exercises/<domain>/<slug>/`
3. Every source you cite must be registered in `sources/*.yaml` and follow its license policy: sources without a permissive license may only be summarized in your own words and linked.

## Quality bar

- **Accuracy first.** Never invent data, benchmark results or quotes. Leave it out if you are not sure.
- **Your own words.** Do not copy text from sources.
- **Questions.** Rubric weights sum to 10, at least 2 follow-ups and at least 1 common mistake. Key points must be specific enough for an interviewer to score against.
- **Review.** Content written by AI must be fact-checked by a separate AI reviewer against A/B-grade sources, pass `lal.py lint` with 0 errors, and have its labs pass `verify-exercises` before it is marked `status: reviewed`. Corrections are welcome as `content-fix` issues or pull requests.

## Before you open a pull request

```bash
python3 tools/lal.py lint
```

```bash
python3 -m unittest discover -s tools -p "test_*.py"
```

```bash
python3 tools/lal.py verify-exercises
```

CI runs the same checks on every pull request.

## Changing tools or playbooks

- `tools/lal.py` must use only the Python standard library and stay compatible with 3.9. Add tests to `tools/test_lal.py` for any change.
- Keep the modes consistent when editing `playbooks/`; shared conventions belong in `playbooks/_shared.md`.
- Never commit anything under `learner/` (it is git-ignored).
- README images are rendered by `python3 docs/assets/build_assets.py` with a local Chrome; edit the copy, numbers or colors there and rerun it rather than editing the PNG files. When content counts change, update the numbers in both READMEs and the images.

## License

By contributing you agree that code is released under MIT and content under CC BY-SA 4.0; see [LICENSE](LICENSE) and [LICENSE-CONTENT.md](LICENSE-CONTENT.md).
