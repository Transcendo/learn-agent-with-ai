"""tools/lal.py 的单元测试（只用标准库）。

运行：python3 -m unittest discover -s tools -p "test_*.py" -v
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
_spec = importlib.util.spec_from_file_location("lal", HERE / "lal.py")
lal = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lal)


def ev(day, qid, topics, score, difficulty=3, mode="learn", **extra):
    e = {"ts": f"{day}T10:00:00+08:00", "mode": mode, "question_id": qid, "topics": topics,
         "difficulty": difficulty, "score": score}
    e.update(extra)
    return e


class YamlTests(unittest.TestCase):
    def test_mappings_sequences_and_flow(self):
        text = (
            "# 注释\n"
            "id: x  # 行尾注释\n"
            "n: 3\nf: 0.5\nb: true\nnothing: ~\n"
            "url: https://a.b/c#frag\n"
            "quoted: \"a: b\"\n"
            "single: 'it''s'\n"
            "flow: [a, 'b c', {k: v, n: [1, 2]}]\n"
            "items:\n"
            "  - id: one\n"
            "    path: p\n"
            "  - two\n"
            "same_indent:\n"
            "- s1\n"
            "- s2\n"
        )
        self.assertEqual(lal.parse_yaml(text), {
            "id": "x", "n": 3, "f": 0.5, "b": True, "nothing": None,
            "url": "https://a.b/c#frag", "quoted": "a: b", "single": "it's",
            "flow": ["a", "b c", {"k": "v", "n": [1, 2]}],
            "items": [{"id": "one", "path": "p"}, "two"],
            "same_indent": ["s1", "s2"],
        })

    def test_block_scalars(self):
        text = "a: >\n  one\n  two\n\n  three\nb: |-\n  l1\n  l2\nc: 1\n"
        self.assertEqual(lal.parse_yaml(text), {"a": "one two\nthree\n", "b": "l1\nl2", "c": 1})

    def test_errors(self):
        with self.assertRaises(lal.YAMLError):
            lal.parse_yaml("a: 1\n   b: 2\n")
        with self.assertRaises(lal.YAMLError):
            lal.parse_yaml("a: 1\na: 2\n")
        with self.assertRaises(lal.YAMLError):
            lal.parse_yaml("a: [1, 2\n")

    def test_frontmatter_and_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "n.md"
            p.write_text("---\nid: t\ntags: [a]\n---\n\n## 一\n\nx\n\n## 二\ny\n", encoding="utf-8")
            meta, body = lal.load_frontmatter(p)
        self.assertEqual(meta, {"id": "t", "tags": ["a"]})
        self.assertEqual(lal.sections(body), [("一", "x"), ("二", "y")])

    def test_rubric_rows(self):
        rows = lal.rubric_rows("| # | 要点 | 权重 |\n|---|---|---|\n| 1 | a | 4 |\n| 2 | b | 6 |\n")
        self.assertEqual(rows, [("a", 4.0), ("b", 6.0)])


class StateTests(unittest.TestCase):
    def test_first_primary_evidence_capped_at_4(self):
        m, _ = lal.compute_state([ev("2026-11-01", "q.a.0001", ["a.x"], 1.0, 3)])
        self.assertEqual(m["a.x"]["score"], 4.0)

    def test_easy_questions_cannot_prove_high_mastery(self):
        m, _ = lal.compute_state([ev("2026-11-01", "q.a.0001", ["a.x"], 1.0, 1)])
        self.assertEqual(m["a.x"]["score"], 2.5)

    def test_secondary_topics_get_half_credit_then_slower_ema(self):
        m, _ = lal.compute_state([
            ev("2026-11-01", "q.a.0001", ["a.x", "a.y"], 1.0, 3),
            ev("2026-11-02", "q.a.0002", ["a.z", "a.y"], 0.0, 3),
        ])
        self.assertEqual(m["a.y"]["score"], 1.6)   # 0.5×4 = 2.0，然后 0.8×2.0 + 0.2×0

    def test_first_primary_replaces_secondary_only_estimate(self):
        m, _ = lal.compute_state([
            ev("2026-11-01", "q.a.0001", ["a.x", "a.y"], 1.0, 3),
            ev("2026-11-02", "q.a.0002", ["a.y"], 0.5, 3),
        ])
        self.assertEqual(m["a.y"]["score"], 2.5)

    def test_primary_ema(self):
        m, _ = lal.compute_state([
            ev("2026-11-01", "q.a.0001", ["a.x"], 1.0, 3),
            ev("2026-11-02", "q.a.0002", ["a.x"], 0.0, 3),
        ])
        self.assertEqual(m["a.x"]["score"], 2.4)

    def test_sm2_progression_and_reset(self):
        events = [ev("2026-11-01", "q.a.0001", ["a.x"], 1.0),
                  ev("2026-11-02", "q.a.0001", ["a.x"], 1.0),
                  ev("2026-11-05", "q.a.0001", ["a.x"], 1.0)]
        _, q = lal.compute_state(events)
        item = q["q.a.0001"]
        self.assertEqual((item["reps"], item["interval"], item["due"]), (3, 8, "2026-11-13"))
        _, q = lal.compute_state(events + [ev("2026-11-13", "q.a.0001", ["a.x"], 0.2)])
        self.assertEqual((q["q.a.0001"]["reps"], q["q.a.0001"]["interval"]), (0, 1))

    def test_same_day_repeat_does_not_extend_interval(self):
        _, q = lal.compute_state([ev("2026-11-01", "q.a.0001", ["a.x"], 0.9),
                                  ev("2026-11-01", "q.a.0001", ["a.x"], 1.0, mode="interview")])
        self.assertEqual(q["q.a.0001"]["reps"], 1)
        _, q = lal.compute_state([ev("2026-11-01", "q.a.0001", ["a.x"], 0.9),
                                  ev("2026-11-01", "q.a.0001", ["a.x"], 0.2, mode="interview")])
        self.assertEqual(q["q.a.0001"]["reps"], 0)

    def test_placement_not_queued_and_met_needs_two_answers(self):
        events = [ev("2026-11-01", "q.a.0001", ["a.x"], 1.0, 3, mode="placement")]
        m, q = lal.compute_state(events)
        self.assertEqual(q, {})
        self.assertFalse(lal.is_met(m, "a.x", 3))   # 4.0 ≥ 3，但只有一次直接考察
        self.assertTrue(lal.is_met(m, "a.x", 2))
        m, _ = lal.compute_state(events + [ev("2026-11-02", "q.a.0002", ["a.x"], 1.0, 3)])
        self.assertTrue(lal.is_met(m, "a.x", 3))

    def test_adhoc_counts_for_mastery_but_not_queue(self):
        m, q = lal.compute_state([ev("2026-11-01", "adhoc", ["a.x"], 1.0)])
        self.assertIn("a.x", m)
        self.assertEqual(q, {})

    def test_skip_events(self):
        events = [{"ts": "2026-11-01T10:00:00+08:00", "mode": "skip", "topics": ["a.x", "a.y"]},
                  {"ts": "2026-11-02T10:00:00+08:00", "mode": "unskip", "topics": ["a.y"]}]
        self.assertEqual(lal.skipped_topics(events), {"a.x"})
        self.assertEqual(lal.compute_state(events), ({}, {}))

    def test_decay_after_30_days(self):
        mastery = {"a.x": {"score": 4.0, "last_seen": "2026-08-01"}}
        os.environ["LAL_TODAY"] = (date(2026, 8, 1) + timedelta(days=90)).isoformat()
        try:
            self.assertAlmostEqual(lal.effective(mastery, "a.x"), round(4.0 * 0.9 ** 2, 2))
        finally:
            del os.environ["LAL_TODAY"]


SECTIONS_NOTE = "".join(f"## {s}\n\n内容\n\n" for s in lal.NOTE_SECTIONS)
QUESTION_BODY = """## 题目

讲讲 X。

## 考察意图

意图

## 参考答案要点

1. 要点

## 评分 Rubric

| # | 要点 | 权重 |
|---|---|---|
| 1 | a | {w1} |
| 2 | b | 4 |

## 追问链

1. 追问一
2. 追问二

## 常见错误 / 减分项

- 错误
"""


class RepoTestCase(unittest.TestCase):
    """在临时目录中搭一个最小内容仓库，端到端运行命令行（只提供夹具，不含用例）。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        r = self.root
        (r / "tools").mkdir()
        shutil.copy(HERE / "lal.py", r / "tools/lal.py")
        shutil.copytree(REPO / "templates/learner", r / "templates/learner")
        self.w("curriculum/taxonomy.yaml", """levels:
  L1: 入门
levels_en:
  L1: Beginner
domains:
  - id: agent
    title: 智能体
    title_en: Agents
    topics:
      - {id: agent.loop, title: Agent 循环, title_en: The Agent Loop, level: L1}
      - {id: agent.memory, title: 记忆, title_en: Agent Memory, level: L2}
      - {id: agent.react, title: ReAct, title_en: "ReAct (Reason, Act)", level: L2}
""")
        self.w("curriculum/roles/test.yaml", """id: role.test
title: 测试岗位
title_en: Test Role
interview_mix: {concept: 0.5, design: 0.5}
requirements:
  - {topic: agent.loop, target: 3, weight: high}
  - {topic: agent.memory, target: 3, weight: medium}
  - {topic: agent.react, target: 2, weight: low}
""")
        self.w("curriculum/paths/test.yaml", """id: path.test
title: 测试路径
title_en: Test Path
for_role: role.test
stages:
  - name: 第一阶段
    name_en: Stage One
    goal: 目标一
    goal_en: Goal one
    topics: [agent.loop]
    checkpoint: {questions: 1, pass: 0.6}
  - name: 第二阶段
    name_en: Stage Two
    topics: [agent.memory, agent.react]
""")
        self.w("sources/registry.yaml", """sources:
  - id: src.x
    title: X
    url: https://example.com
    type: article
    lang: en
    license: MIT
    reuse: adapt
    trust: B
    status: candidate
""")
        self.w("knowledge/agent/loop.md", "---\nid: agent.loop\ntitle: Loop\nlevel: L1\nprerequisites: []\n"
               "interview_weight: high\nsources:\n  - id: src.x\nrelated_questions: [q.agent.0001]\n"
               "status: draft\nupdated: 2026-11-17\n---\n\n" + SECTIONS_NOTE)
        self.w("questions/agent/0001-x.md", "---\nid: q.agent.0001\ntitle: X\ntopics: [agent.loop]\ntype: concept\n"
               "difficulty: 3\nroles: [role.test]\ninterview_weight: high\nstatus: draft\nupdated: 2026-11-17\n---\n\n"
               + QUESTION_BODY.format(w1=6))

    def tearDown(self):
        self.tmp.cleanup()

    def w(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def run_cli(self, *args, today="2026-11-17", check=True, env_lang=None):
        env = dict(os.environ, LAL_ROOT=str(self.root), LAL_TODAY=today)
        env.pop("LAL_LANG", None)
        if env_lang:
            env["LAL_LANG"] = env_lang
        r = subprocess.run([sys.executable, str(self.root / "tools/lal.py"), *args],
                           capture_output=True, text=True, env=env)
        if check and r.returncode != 0:
            self.fail(f"lal {' '.join(args)} 失败：\n{r.stdout}\n{r.stderr}")
        return r

    def onboard(self, language="zh"):
        self.run_cli("init")
        p = self.root / "learner/profile.yaml"
        t = p.read_text(encoding="utf-8")
        t = t.replace("onboarded: false", "onboarded: true")
        t = t.replace("language: zh", f"language: {language}")
        t = t.replace("target_role: role.agent-engineer", "target_role: role.test")
        t = t.replace("active_path: path.agent-engineer-30d", "active_path: path.test")
        p.write_text(t, encoding="utf-8")


class CliTests(RepoTestCase):

    def test_lint_clean_and_detects_errors(self):
        self.assertEqual(self.run_cli("lint").returncode, 0)
        self.w("questions/agent/0002-bad.md", "---\nid: q.agent.0002\ntitle: B\ntopics: [agent.nope]\ntype: concept\n"
               "difficulty: 3\ninterview_weight: low\nstatus: draft\nupdated: 2026-11-17\n---\n\n"
               + QUESTION_BODY.format(w1=5))
        r = self.run_cli("lint", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("rubric 权重合计为 9", r.stdout)
        self.assertIn("未登记的主题：agent.nope", r.stdout)

    def test_lint_requires_roles_of_primary_topic(self):
        p = self.root / "questions/agent/0001-x.md"
        p.write_text(p.read_text(encoding="utf-8").replace("roles: [role.test]", "roles: [role.other]"),
                     encoding="utf-8")
        self.w("curriculum/roles/other.yaml", "id: role.other\ntitle: 其他\ntitle_en: Other\ninterview_mix: {concept: 1}\n"
               "requirements:\n  - {topic: agent.memory, target: 3, weight: low}\n")
        r = self.run_cli("lint", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("roles 缺少要求主主题 agent.loop 的岗位", r.stdout)

    def test_calibrate(self):
        cases = [
            {"id": "c1", "question_id": "q.agent.0001", "level": "good", "answer": "好", "expected": [0.7, 1.0]},
            {"id": "c2", "question_id": "q.agent.0001", "level": "medium", "answer": "中", "expected": [0.4, 0.7]},
            {"id": "c3", "question_id": "q.agent.0001", "level": "bad", "answer": "差", "expected": [0.0, 0.3]},
        ]
        self.w("evals/grader/cases.jsonl", "\n".join(json.dumps(c, ensure_ascii=False) for c in cases) + "\n")
        self.assertIn("3 条", self.run_cli("calibrate").stdout)
        self.w("res.jsonl", '{"case_id": "c1", "score": 0.9}\n{"case_id": "c2", "score": 0.5}\n{"case_id": "c3", "score": 0.1}\n')
        self.assertEqual(self.run_cli("calibrate", "--results", str(self.root / "res.jsonl")).returncode, 0)
        self.w("res.jsonl", '{"case_id": "c1", "score": 0.4}\n{"case_id": "c2", "score": 0.5}\n{"case_id": "c3", "score": 0.1}\n')
        r = self.run_cli("calibrate", "--results", str(self.root / "res.jsonl"), check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("顺序", r.stdout)

    def test_onboarding_gate(self):
        self.assertIn("尚未完成建档", self.run_cli("status").stdout)
        self.run_cli("init")
        self.assertIn("尚未完成建档", self.run_cli("status").stdout)
        self.assertNotEqual(self.run_cli("next", check=False).returncode, 0)

    def test_learning_flow(self):
        self.onboard()
        nxt = json.loads(self.run_cli("next", "--json").stdout)
        self.assertEqual((nxt["kind"], nxt["topic"]), ("topic", "agent.loop"))

        out = self.run_cli("record", "--mode", "learn", "--question", "q.agent.0001", "--score", "0.9").stdout
        self.assertIn("agent.loop 0.0→4.0", out)   # 证据 4.5，首次直接考察封顶 4
        self.assertIn("下次复习 2026-11-18", out)

        # 7 天内做过的题不会再被选中，缺口变成临时题
        pick = json.loads(self.run_cli("pick", "-n", "2", "--json").stdout)
        self.assertEqual(pick["selected"], [])
        self.assertEqual(pick["recent_excluded"], 1)
        self.assertEqual(pick["adhoc_needed"], 2)

        # 目标 ≥ 3 时一次答好还不算达标，需要第二次直接考察
        self.assertEqual(json.loads(self.run_cli("next", "--json").stdout)["topic"], "agent.loop")
        self.run_cli("record", "--mode", "learn", "--question", "adhoc", "--title", "第二道题",
                     "--topics", "agent.loop", "--difficulty", "3", "--score", "0.8")
        # 阶段 1 达标 → 检查点
        nxt = json.loads(self.run_cli("next", "--json").stdout)
        self.assertEqual((nxt["kind"], nxt["stage_tag"]), ("checkpoint", "path.test#1"))
        self.run_cli("record", "--mode", "checkpoint", "--question", "adhoc", "--title", "检查点题",
                     "--topics", "agent.loop", "--difficulty", "3", "--score", "0.8", "--stage", "path.test#1",
                     "--session", "cp1")
        nxt = json.loads(self.run_cli("next", "--json").stdout)
        self.assertEqual(nxt["topic"], "agent.memory")
        self.assertIsNone(nxt["note"])

        # 跳过后推进到下一个主题；临时题必须带题目原文
        self.run_cli("skip", "agent.memory")
        self.assertEqual(json.loads(self.run_cli("next", "--json").stdout)["topic"], "agent.react")
        r = self.run_cli("record", "--mode", "learn", "--question", "adhoc", "--topics", "agent.react",
                         "--score", "0.5", check=False)
        self.assertNotEqual(r.returncode, 0)

        # 低分进入错题本；到期复习；进度报告；重算幂等
        self.run_cli("record", "--mode", "interview", "--question", "adhoc", "--title", "讲讲 ReAct",
                     "--type", "concept", "--topics", "agent.react", "--difficulty", "2", "--score", "0.3",
                     "--missed", "没讲 Observation", "--dims", "2,2,3,2")
        self.assertIn("讲讲 ReAct", (self.root / "learner/mistakes.md").read_text(encoding="utf-8"))
        due = json.loads(self.run_cli("due", "--json", today="2026-11-18").stdout)
        self.assertEqual([d["id"] for d in due["due"]], ["q.agent.0001"])
        prog = json.loads(self.run_cli("progress", "--json").stdout)
        self.assertEqual(prog["role"], "role.test")
        self.assertTrue(any(r["skipped"] for r in prog["topics"] if r["topic"] == "agent.memory"))
        before = (self.root / "learner/mastery.json").read_text(encoding="utf-8")
        self.run_cli("rebuild")
        self.assertEqual(before, (self.root / "learner/mastery.json").read_text(encoding="utf-8"))

    def test_verify_exercises(self):
        base = "exercises/agent/demo"
        self.w(f"{base}/README.md", "---\nid: ex.agent.demo\ntitle: Demo\ntopics: [agent.loop]\ndifficulty: 1\n"
               "run: \"python3 -m unittest discover -s tests -t .\"\nstatus: draft\nupdated: 2026-11-17\n---\n\n## 目标\n")
        self.w(f"{base}/starter/mod.py", "def add(a, b):\n    raise NotImplementedError\n")
        self.w(f"{base}/solution/mod.py", "def add(a, b):\n    return a + b\n")
        self.w(f"{base}/tests/__init__.py", "")
        self.w(f"{base}/tests/test_mod.py", "import unittest\nfrom mod import add\n\n"
               "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n")
        self.assertEqual(self.run_cli("verify-exercises").returncode, 0)
        self.w(f"{base}/starter/mod.py", "def add(a, b):\n    return a + b\n")   # 起始代码不应直接通过
        self.assertEqual(self.run_cli("verify-exercises", check=False).returncode, 1)

    def test_lint_check_stale_and_volatility(self):
        # agent.loop 默认 medium(180天)，更新于 2026-11-17；把 today 设为 2027-06-01 应超期
        r = self.run_cli("lint", "--check-stale", "--json", today="2027-06-01")
        data = json.loads(r.stdout)
        self.assertEqual(data["errors"], [])
        self.assertEqual([s["topic"] for s in data["stale_notes"]], ["agent.loop"])
        r2 = self.run_cli("lint", "--check-stale", "--fail-on-stale", today="2027-06-01", check=False)
        self.assertEqual(r2.returncode, 1)
        # 非法 volatility 应报错
        p = self.root / "curriculum/taxonomy.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("level: L1}", "level: L1, volatility: ultra}"), encoding="utf-8")
        r3 = self.run_cli("lint", check=False)
        self.assertEqual(r3.returncode, 1)
        self.assertIn("volatility 非法", r3.stdout)

    def test_pick_selects_coding_question_and_lint_checks_exercise(self):
        self.onboard()
        base = "exercises/agent/demo"
        self.w(f"{base}/README.md", "---\nid: ex.agent.demo\ntitle: Demo\ntopics: [agent.loop]\ndifficulty: 2\n"
               "run: \"python3 -m unittest discover -s tests -t .\"\nstatus: reviewed\nupdated: 2026-11-17\n---\n\n## 目标\n")
        self.w(f"{base}/starter/m.py", "x = 1\n")
        self.w(f"{base}/tests/t.py", "")
        self.w("questions/agent/0002-code.md", "---\nid: q.agent.0002\ntitle: 写循环\ntopics: [agent.loop]\ntype: coding\n"
               "difficulty: 3\nroles: [role.test]\nexercise: ex.agent.demo\ninterview_weight: high\nstatus: reviewed\n"
               "updated: 2026-11-17\n---\n\n" + QUESTION_BODY.format(w1=6))
        self.assertEqual(self.run_cli("lint").returncode, 0)
        picked = json.loads(self.run_cli("pick", "--type", "coding", "-n", "1", "--json").stdout)
        self.assertEqual([c["id"] for c in picked["selected"]], ["q.agent.0002"])
        self.assertEqual(picked["selected"][0]["exercise"], "ex.agent.demo")
        self.assertEqual(picked["coding_slots"], 0)
        # 指向不存在的 exercise 应 lint 失败
        q = self.root / "questions/agent/0002-code.md"
        q.write_text(q.read_text(encoding="utf-8").replace("ex.agent.demo", "ex.agent.missing"), encoding="utf-8")
        r = self.run_cli("lint", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("exercise 中的实验不存在", r.stdout)

    def test_export_site_and_sync_sources(self):
        out = self.root / "site/public/data/catalog.json"
        self.run_cli("export-site", "--out", str(out))
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], 2)
        self.assertEqual(data["stats"]["notes"], 1)
        self.assertEqual(data["stats"]["questions"], 1)
        self.assertEqual(len(data["taxonomy"][0]["topics"]), 3)
        # sync-sources --check 显示 1 条被引用但仍为 candidate
        chk1 = json.loads(self.run_cli("sync-sources", "--check", "--json").stdout)
        self.assertEqual(chk1["referenced_still_candidate"], ["src.x"])
        # sync-sources --init 批量升级为 ingested 并保持 lint 0 错误
        res = json.loads(self.run_cli("sync-sources", "--init", "--json").stdout)
        self.assertEqual(res["updated"], 1)
        self.assertEqual(self.run_cli("lint").returncode, 0)
        chk2 = json.loads(self.run_cli("sync-sources", "--check", "--json").stdout)
        self.assertEqual(chk2["referenced_still_candidate"], [])
        self.assertEqual(chk2["ingested_count"], 1)


NOTE_BODY_EN = "".join(f"## {s}\n\ncontent\n\n" for s in lal.NOTE_SECTIONS_EN)
QUESTION_BODY_EN = """## Question

Explain X.

## What it tests

Intent.

## Key points

1. Point

## Rubric

| # | Point | Weight |
|---|---|---|
| 1 | a | {w1} |
| 2 | b | {w2} |

## Follow-ups

1. Follow-up one
2. Follow-up two

## Common mistakes

- Mistake
"""


class I18nUnitTests(unittest.TestCase):
    def tearDown(self):
        lal.set_lang("zh", "default")

    def test_pick_lang_precedence(self):
        self.assertEqual(lal.pick_lang("en", "zh", "zh"), ("en", "cli"))
        self.assertEqual(lal.pick_lang(None, "en", "zh"), ("en", "env"))
        self.assertEqual(lal.pick_lang(None, None, "en"), ("en", "profile"))
        self.assertEqual(lal.pick_lang(None, "fr", "en-US"), ("en", "profile"))   # 无法识别的值被忽略
        self.assertEqual(lal.pick_lang(None, None, None), ("zh", "default"))
        self.assertEqual(lal.norm_lang("zh_CN"), "zh")
        self.assertEqual(lal.norm_lang("English"), "en")

    def test_tx_loc_and_both(self):
        lal.set_lang("en", "cli")
        self.assertEqual(lal.tx("中", "en"), "en")
        self.assertEqual(lal.loc({"title": "循环", "title_en": "Loop"}), "Loop")
        self.assertEqual(lal.loc({"title": "循环"}), "循环")
        self.assertEqual(lal.both("中", "en"), "en")
        lal.set_lang("zh", "default")
        self.assertEqual(lal.loc({"title": "循环", "title_en": "Loop"}), "循环")
        self.assertEqual(lal.both("中", "en"), "中\nen")

    def test_body_digest_normalization(self):
        d = lal.body_digest("## A\n\ntext\n")
        self.assertEqual(len(d), 12)
        self.assertEqual(d, lal.body_digest("\n\n## A   \n\ntext\t\n\n\n"))
        self.assertNotEqual(d, lal.body_digest("## A\n\ntext changed\n"))

    def test_translation_file_detection(self):
        self.assertEqual(lal.translation_lang(Path("knowledge/agent/loop.en.md")), "en")
        self.assertEqual(lal.translation_lang(Path("exercises/a/b/README.en.md")), "en")
        self.assertIsNone(lal.translation_lang(Path("knowledge/agent/loop.md")))
        self.assertIsNone(lal.translation_lang(Path("knowledge/agent/loop.fr.md")))
        self.assertEqual(lal.translation_source(Path("q/0001-x.en.md")), Path("q/0001-x.md"))

    def test_exercise_run_problem(self):
        ran_failed = "F\n======\nFAIL: test_add (tests.test_mod.T)\n------\nRan 1 test in 0.001s\n\nFAILED (failures=1)\n"
        self.assertIsNone(lal.exercise_run_problem(ran_failed, 1, expect_pass=False))
        self.assertIsNone(lal.exercise_run_problem("....\nRan 4 tests in 0.01s\n\nOK\n", 0, expect_pass=True))
        self.assertIn("直接通过", lal.exercise_run_problem("Ran 4 tests in 0.01s\n\nOK\n", 0, expect_pass=False))
        self.assertIn("Ran 0 tests", lal.exercise_run_problem("\nRan 0 tests in 0.000s\n\nOK\n", 0, expect_pass=True))
        self.assertIn("Ran 0 tests", lal.exercise_run_problem("\nRan 0 tests in 0.000s\n\nNO TESTS RAN\n", 5,
                                                              expect_pass=False))
        load_fail = ("E\n======\nERROR: test_mod (unittest.loader._FailedTest)\n------\nImportError: Failed to import "
                     "test module: test_mod\nSyntaxError: invalid syntax\n\nRan 1 test in 0.000s\n\nFAILED (errors=1)\n")
        self.assertIn("_FailedTest", lal.exercise_run_problem(load_fail, 1, expect_pass=False))
        crash = 'Traceback (most recent call last):\n  File "demo.py", line 1\nModuleNotFoundError: No module named "x"\n'
        self.assertIn("ModuleNotFoundError", lal.exercise_run_problem(crash, 1, expect_pass=False))
        # 测试运行后、在用例内部出现的 ImportError 属于正常的测试失败
        in_test = "E\n======\nERROR: test_a (tests.t.T)\nImportError: cannot import name 'f'\n\nRan 3 tests in 0.1s\n\nFAILED (errors=1)\n"
        self.assertIsNone(lal.exercise_run_problem(in_test, 1, expect_pass=False))


class I18nCliTests(RepoTestCase):
    """双语输出、译文加载与校验、i18n 命令、export-site 译文字段。"""

    def translate_note(self, body=None, title="The Agent Loop", digest=None, extra=""):
        src = self.root / "knowledge/agent/loop.md"
        digest = digest or lal.body_digest(lal.load_frontmatter(src)[1])
        self.w("knowledge/agent/loop.en.md", f"---\nid: agent.loop\nlang: en\ntitle: {title}\n{extra}"
               f"source_digest: {digest}\ntranslated: 2026-11-17\n---\n\n" + (body or NOTE_BODY_EN))

    def translate_question(self, w1=6, w2=4, title="Explain X in English"):
        src = self.root / "questions/agent/0001-x.md"
        digest = lal.body_digest(lal.load_frontmatter(src)[1])
        self.w("questions/agent/0001-x.en.md", f"---\nid: q.agent.0001\nlang: en\ntitle: {title}\n"
               f"source_digest: {digest}\ntranslated: 2026-11-17\n---\n\n" + QUESTION_BODY_EN.format(w1=w1, w2=w2))

    def lint_json(self):
        return json.loads(self.run_cli("lint", "--json", check=False).stdout)

    def test_lang_flag_position_and_precedence(self):
        both = self.run_cli("status").stdout                       # 无档案、未指定语言：中英文都给出
        self.assertIn("尚未完成建档", both)
        self.assertIn("Not onboarded yet", both)
        for args in (("--lang", "en", "status"), ("status", "--lang", "en")):
            out = self.run_cli(*args).stdout
            self.assertIn("Not onboarded yet", out)
            self.assertNotIn("尚未完成建档", out)
        self.assertNotIn("尚未完成建档", self.run_cli("status", env_lang="en").stdout)
        self.assertNotIn("Not onboarded", self.run_cli("--lang", "zh", "status").stdout)
        r = self.run_cli("--lang", "en", "next", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Not onboarded yet", r.stderr)

        self.onboard(language="en")
        self.assertIn("Next: Stage One · agent.loop The Agent Loop", self.run_cli("status").stdout)   # profile
        self.assertIn("下一步：第一阶段 · agent.loop Agent 循环", self.run_cli("status", env_lang="zh").stdout)  # env > profile
        self.assertIn("Next:", self.run_cli("status", "--lang", "en", env_lang="zh").stdout)          # cli > env

    def test_english_learner_output(self):
        self.onboard(language="en")
        self.translate_note()
        out = self.run_cli("next").stdout
        self.assertIn("Stage One → agent.loop The Agent Loop", out)
        self.assertIn("(English: knowledge/agent/loop.en.md)", out)
        nxt = json.loads(self.run_cli("next", "--json").stdout)     # JSON 的键不随语言变化，附带英文字段
        self.assertEqual((nxt["title"], nxt["title_en"], nxt["stage_name_en"]), ("Agent 循环", "The Agent Loop", "Stage One"))
        self.assertEqual(nxt["note_en"], "knowledge/agent/loop.en.md")
        topic = self.run_cli("topic", "agent.loop").stdout
        self.assertIn("mastery 0.0 / target 3", topic)
        self.assertIn("English: knowledge/agent/loop.en.md", topic)
        out = self.run_cli("record", "--mode", "learn", "--question", "q.agent.0001", "--score", "0.3").stdout
        self.assertIn("Recorded q.agent.0001 score 0.30", out)
        self.assertIn("added to the mistake log", out)
        self.assertIn("- Topics: agent.loop", (self.root / "learner/mistakes.md").read_text(encoding="utf-8"))
        self.assertIn("Nothing due; next due: 2026-11-18", self.run_cli("due").stdout)
        self.assertIn("Marked as skipped", self.run_cli("skip", "agent.react").stdout)
        prog = self.run_cli("progress").stdout
        self.assertIn("**Role readiness**", prog)
        self.assertIn("ReAct (Reason, Act)", self.run_cli("progress", "--json").stdout)
        self.assertIn("Rebuilt:", self.run_cli("rebuild").stdout)
        self.assertIn("Role role.test", self.run_cli("pick", "-n", "1").stdout)
        for cmd in ("next", "status", "topic agent.loop", "due", "progress"):
            out = self.run_cli(*cmd.split()).stdout
            self.assertNotIn("掌握度", out, cmd)
            self.assertNotIn("目标", out, cmd)

    def test_init_with_lang_writes_profile_language(self):
        self.assertIn("Created:", self.run_cli("--lang", "en", "init").stdout)
        self.assertIn("language: en", (self.root / "learner/profile.yaml").read_text(encoding="utf-8"))

    def test_find(self):
        hits = json.loads(self.run_cli("find", "agent.loop", "--json").stdout)
        self.assertEqual((hits[0]["id"], hits[0]["score"]), ("agent.loop", 100))
        self.assertEqual(hits[0]["title_en"], "The Agent Loop")
        hits = json.loads(self.run_cli("find", "agent memory", "--json").stdout)   # 匹配 title_en
        self.assertEqual([h["id"] for h in hits], ["agent.memory"])
        self.translate_question()
        hits = json.loads(self.run_cli("find", "in english", "--json").stdout)    # 匹配译文标题
        self.assertEqual([(h["kind"], h["id"]) for h in hits], [("question", "q.agent.0001")])
        self.assertIn("没有匹配结果", self.run_cli("find", "zzz-nothing").stdout)
        self.assertIn("No matches", self.run_cli("--lang", "en", "find", "zzz-nothing").stdout)
        self.assertIn("agent.memory  Agent Memory  (L2, no note yet)",
                      self.run_cli("find", "memory", "--lang", "en").stdout)

    def test_coverage(self):
        data = json.loads(self.run_cli("coverage", "--json").stdout)
        rows = {r["topic"]: r for r in data["rows"]}
        self.assertEqual(set(rows), {"agent.loop", "agent.memory", "agent.react"})
        self.assertEqual((rows["agent.loop"]["questions"], rows["agent.loop"]["need_questions"]), (1, 3))
        self.assertFalse(rows["agent.loop"]["complete"])
        self.assertIn("| 优先级 |", self.run_cli("coverage", "--todo").stdout)
        # 只保留一个主题，补足题目后全部完整：--todo 输出一行提示而不是空表头
        self.w("curriculum/taxonomy.yaml", "domains:\n  - id: agent\n    title: 智能体\n    title_en: Agents\n"
               "    topics:\n      - {id: agent.loop, title: Agent 循环, title_en: The Agent Loop, level: L1}\n")
        self.w("curriculum/roles/test.yaml", "id: role.test\ntitle: 测试岗位\ntitle_en: Test Role\n"
               "interview_mix: {concept: 1}\nrequirements:\n  - {topic: agent.loop, target: 3, weight: low}\n")
        self.w("curriculum/paths/test.yaml", "id: path.test\ntitle: 测试路径\ntitle_en: Test Path\nfor_role: role.test\n"
               "stages:\n  - name: 第一阶段\n    name_en: Stage One\n    topics: [agent.loop]\n")
        self.w("questions/agent/0002-y.md", "---\nid: q.agent.0002\ntitle: Y\ntopics: [agent.loop]\ntype: concept\n"
               "difficulty: 3\nroles: [role.test]\ninterview_weight: low\nstatus: draft\nupdated: 2026-11-17\n---\n\n"
               + QUESTION_BODY.format(w1=6))
        out = self.run_cli("coverage", "--todo").stdout
        self.assertIn("完整主题 1/1", out)
        self.assertIn("全部主题已完整覆盖", out)
        self.assertNotIn("| 优先级 |", out)
        self.assertIn("All topics are fully covered", self.run_cli("--lang", "en", "coverage", "--todo").stdout)

    def test_lint_requires_english_curriculum_fields(self):
        p = self.root / "curriculum/taxonomy.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace(", title_en: Agent Memory", ""), encoding="utf-8")
        p = self.root / "curriculum/paths/test.yaml"
        p.write_text(p.read_text(encoding="utf-8").replace("    goal_en: Goal one\n", ""), encoding="utf-8")
        r = self.run_cli("lint", check=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("agent.memory 缺少 title_en", r.stdout)
        self.assertIn("第 1 阶段 缺少 goal_en", r.stdout)
        self.assertIn("errors", self.run_cli("--lang", "en", "lint", check=False).stdout)

    def test_good_translations_load_and_lint_clean(self):
        self.translate_note()
        self.translate_question()
        data = self.lint_json()
        self.assertEqual((data["errors"], data["warnings"]), ([], []))
        # 译文不进入主索引（否则会与原文 ID 重复）
        self.assertEqual((data["counts"]["notes"], data["counts"]["questions"], data["counts"]["translations"]), (1, 1, 2))
        repo = lal.Repo(self.root)
        self.assertEqual(sorted(repo.translations), [("note", "agent.loop", "en"), ("question", "q.agent.0001", "en")])
        self.assertEqual(repo.title_en("question", "q.agent.0001"), "Explain X in English")

    def test_stale_translation_warns_and_stamp_fixes_it(self):
        self.translate_note()
        src = self.root / "knowledge/agent/loop.md"
        src.write_text(src.read_text(encoding="utf-8") + "新增一段。\n", encoding="utf-8")
        r = self.run_cli("lint")                                      # 过期只是警告，不影响退出码
        self.assertIn("译文已过期 / translation is stale", r.stdout)
        stale = json.loads(self.run_cli("i18n", "--stale", "--json").stdout)
        self.assertEqual([x["id"] for x in stale["stale"]], ["agent.loop"])
        self.assertEqual(stale["summary"]["notes"], {"total": 1, "translated": 1, "stale": 1})
        out = self.run_cli("i18n", "--stamp", "knowledge/agent/loop.en.md", today="2026-12-01").stdout
        self.assertIn("已更新 knowledge/agent/loop.en.md", out)
        text = (self.root / "knowledge/agent/loop.en.md").read_text(encoding="utf-8")
        self.assertIn("translated: 2026-12-01", text)
        self.assertIn(f"source_digest: {lal.body_digest(lal.load_frontmatter(src)[1])}", text)
        self.assertTrue(text.endswith(NOTE_BODY_EN))                  # 正文原样保留
        self.assertEqual(self.lint_json()["warnings"], [])

    def test_translation_lint_errors(self):
        self.translate_question(w1=5, w2=5)                           # 原文权重为 6 / 4
        self.translate_note(body=NOTE_BODY_EN.replace("## Hands-on\n\ncontent\n\n", ""), extra="level: L1\n")
        self.w("knowledge/agent/nope.en.md", "---\nid: agent.nope\nlang: en\ntitle: Nope\nsource_digest: abcdefabcdef\n"
               "translated: 2026-11-17\n---\n\n" + NOTE_BODY_EN)
        errors = "\n".join(self.lint_json()["errors"])
        self.assertIn("questions/agent/0001-x.en.md: Rubric 与原文不一致", errors)
        self.assertIn("knowledge/agent/loop.en.md: 缺少章节：['Hands-on']", errors)
        self.assertIn("译文不应重复原文的元数据", errors)
        self.assertIn("译文 ID agent.nope 没有对应的知识点原文", errors)
        self.assertEqual(self.run_cli("lint", check=False).returncode, 1)
        # 章节顺序错误同样是错误
        body = NOTE_BODY_EN.replace("## TL;DR\n\ncontent\n\n", "") + "## TL;DR\n\ncontent\n"
        self.translate_note(body=body)
        (self.root / "knowledge/agent/nope.en.md").unlink()
        self.translate_question()
        self.assertEqual(self.lint_json()["errors"], ["knowledge/agent/loop.en.md: 章节顺序与规范不一致"])

    def test_i18n_command(self):
        self.translate_note()
        rep = json.loads(self.run_cli("i18n", "--json").stdout)
        self.assertEqual(rep["summary"]["notes"], {"total": 1, "translated": 1, "stale": 0})
        self.assertEqual(rep["summary"]["questions"], {"total": 1, "translated": 0, "stale": 0})
        self.assertEqual(rep["missing"], [{"kind": "question", "id": "q.agent.0001", "source": "questions/agent/0001-x.md",
                                           "target": "questions/agent/0001-x.en.md"}])
        out = self.run_cli("i18n", "--missing").stdout
        self.assertIn("知识点：1/1（过期 0）", out)
        self.assertIn("questions/agent/0001-x.md → questions/agent/0001-x.en.md", out)
        self.assertIn("questions 0/1 (stale 0)", self.run_cli("i18n", "--lang", "en").stdout)
        r = self.run_cli("i18n", "--stamp", "knowledge/agent/loop.md", check=False)
        self.assertNotEqual(r.returncode, 0)

    def test_export_site_translation_fields(self):
        self.translate_note()
        self.translate_question()
        out = self.root / "catalog.json"
        self.run_cli("export-site", "--out", str(out))
        data = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(data["taxonomy"][0]["title_en"], "Agents")
        self.assertEqual(data["taxonomy"][0]["topics"][0]["title_en"], "The Agent Loop")
        self.assertEqual(data["roles"][0]["title_en"], "Test Role")
        self.assertEqual((data["paths"][0]["title_en"], data["paths"][0]["stages"][0]["name_en"]), ("Test Path", "Stage One"))
        self.assertEqual(data["levels_en"], {"L1": "Beginner"})
        note_tr = data["notes"][0]["translations"]["en"]
        self.assertEqual((note_tr["path"], note_tr["title"], note_tr["stale"]),
                         ("knowledge/agent/loop.en.md", "The Agent Loop", False))
        self.assertEqual(note_tr["sections"][0]["title"], "TL;DR")
        q = data["questions"][0]
        self.assertEqual(q["title_en"], "Explain X in English")
        self.assertEqual([r["weight"] for r in q["translations"]["en"]["rubric"]], [6.0, 4.0])
        self.assertEqual(q["translations"]["en"]["prompt"], "Explain X.")
        self.assertEqual(data["stats"]["translations"], {"en": {"notes": 1, "questions": 1, "exercises": 0}})
        self.assertEqual(data["schema_version"], 2)

    def test_verify_exercises_rejects_starter_that_cannot_load(self):
        base = "exercises/agent/demo"
        self.w(f"{base}/README.md", "---\nid: ex.agent.demo\ntitle: Demo\ntopics: [agent.loop]\ndifficulty: 1\n"
               "run: \"python3 -m unittest discover -s tests -t .\"\nstatus: draft\nupdated: 2026-11-17\n---\n\n## 目标\n")
        self.w(f"{base}/solution/mod.py", "def add(a, b):\n    return a + b\n")
        self.w(f"{base}/tests/__init__.py", "")
        self.w(f"{base}/tests/test_mod.py", "import unittest\nfrom mod import add\n\n"
               "class T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n")
        for starter in ("def add(a, b)\n    return 0\n",          # SyntaxError
                        "def plus(a, b):\n    return 0\n"):        # ImportError：缺少被测试导入的名字
            self.w(f"{base}/starter/mod.py", starter)
            r = self.run_cli("verify-exercises", check=False)
            self.assertEqual(r.returncode, 1, r.stdout)
            self.assertIn("测试模块加载失败", r.stdout)
        self.w(f"{base}/starter/mod.py", "def add(a, b):\n    return 0\n")   # 测试真的运行并失败
        self.assertEqual(self.run_cli("verify-exercises").returncode, 0)


if __name__ == "__main__":
    unittest.main()
