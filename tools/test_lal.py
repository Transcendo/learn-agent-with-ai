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


class CliTests(unittest.TestCase):
    """在临时目录中搭一个最小内容仓库，端到端运行命令行。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        r = self.root
        (r / "tools").mkdir()
        shutil.copy(HERE / "lal.py", r / "tools/lal.py")
        shutil.copytree(REPO / "templates/learner", r / "templates/learner")
        self.w("curriculum/taxonomy.yaml", """domains:
  - id: agent
    title: A
    topics:
      - {id: agent.loop, title: Loop, level: L1}
      - {id: agent.memory, title: Memory, level: L2}
      - {id: agent.react, title: ReAct, level: L2}
""")
        self.w("curriculum/roles/test.yaml", """id: role.test
title: 测试岗位
interview_mix: {concept: 0.5, design: 0.5}
requirements:
  - {topic: agent.loop, target: 3, weight: high}
  - {topic: agent.memory, target: 3, weight: medium}
  - {topic: agent.react, target: 2, weight: low}
""")
        self.w("curriculum/paths/test.yaml", """id: path.test
title: 测试路径
for_role: role.test
stages:
  - name: S1
    topics: [agent.loop]
    checkpoint: {questions: 1, pass: 0.6}
  - name: S2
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

    def run_cli(self, *args, today="2026-11-17", check=True):
        env = dict(os.environ, LAL_ROOT=str(self.root), LAL_TODAY=today)
        r = subprocess.run([sys.executable, str(self.root / "tools/lal.py"), *args],
                           capture_output=True, text=True, env=env)
        if check and r.returncode != 0:
            self.fail(f"lal {' '.join(args)} 失败：\n{r.stdout}\n{r.stderr}")
        return r

    def onboard(self):
        self.run_cli("init")
        p = self.root / "learner/profile.yaml"
        t = p.read_text(encoding="utf-8")
        t = t.replace("onboarded: false", "onboarded: true")
        t = t.replace("target_role: role.agent-engineer", "target_role: role.test")
        t = t.replace("active_path: path.agent-engineer-30d", "active_path: path.test")
        p.write_text(t, encoding="utf-8")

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
        self.w("curriculum/roles/other.yaml", "id: role.other\ntitle: 其他\ninterview_mix: {concept: 1}\n"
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


if __name__ == "__main__":
    unittest.main()
