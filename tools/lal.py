#!/usr/bin/env python3
"""lal：learn-agent-with-ai 命令行工具。只依赖 Python 3.9+ 标准库。

用法：python3 tools/lal.py [--lang zh|en] <命令> [参数]      （python3 tools/lal.py -h 查看全部命令）

输出语言：--lang（放在命令前后均可）> 环境变量 LAL_LANG > learner/profile.yaml 的 language > zh。
JSON 输出的键与语言无关；中文标题在 title 中，英文标题在 title_en 中。

学习者命令（各模式 playbook 调用）：
  init       建立 learner/ 目录（不覆盖已有文件）
  status     一段话的学习状态摘要
  find       按 ID、标题、标签或关键词查找主题和题目
  topic      单个主题的概况：前置主题掌握情况、题目、实验
  skip       标记主题为已掌握、暂不学习
  next       学习路径中的下一个主题，或到期的阶段检查点
  pick       面试选题
  record     记录一次作答，并重算掌握度、复习排期、错题本
  due        到期复习题
  progress   对照岗位能力模型的进度报告
  rebuild    从 events.jsonl 全量重算派生状态

维护者命令：
  lint              校验全部内容（schema、ID、交叉引用、rubric 权重、保鲜期）
  coverage          内容覆盖率与建设优先级
  verify-exercises  验证实验：参考答案通过测试、起始代码不通过
  calibrate         评分员校准：对比 grader 打分与用例的预期区间
  export-site       导出静态文档站所需的 JSON 数据契约（catalog.json）
  sync-sources      激活与巡检外部素材状态（ingested / pinned_ref / 上游变更）
  i18n              译文覆盖率、缺失与过期译文；--stamp 重新计算译文的 source_digest
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(os.environ.get("LAL_ROOT") or Path(__file__).resolve().parent.parent)

STATUSES = {"draft", "reviewed", "deprecated"}
LEVELS = {"L1", "L2", "L3"}
VOLATILITIES = {"high": 90, "medium": 180, "low": 365}
WEIGHTS = {"high": 3, "medium": 2, "low": 1}
INTERVIEW_WEIGHT = {"high": 2, "medium": 1, "low": 0}
Q_TYPES = ["concept", "scenario", "design", "coding", "project"]
MODES = {"learn", "interview", "review", "checkpoint", "placement"}
SENIORITY_ADJ = {"junior": -1.0, "mid": 0.0, "senior": 0.5}
SENIORITY_START = {"junior": 2, "mid": 3, "senior": 4}
LEVEL_HOURS = {"L1": 1.0, "L2": 2.0, "L3": 3.0}   # 从零学会一个主题的粗略时长（小时）
PERMISSIVE = {"MIT", "Apache-2.0", "CC0-1.0", "CC-BY-4.0", "CC-BY-SA-4.0",
              "BSD-2-Clause", "BSD-3-Clause", "Unlicense", "ISC"}
NOTE_SECTIONS = ["TL;DR", "为什么需要它", "核心原理", "关键细节与变体", "工程实践与权衡",
                 "常见误区", "面试视角", "动手", "参考来源"]
Q_SECTIONS = ["题目", "考察意图", "参考答案要点", "评分 Rubric", "追问链", "常见错误 / 减分项"]
# 译文（*.en.md）的固定章节，与中文章节一一对应、顺序相同（规则见 docs/CONTENT_SPEC.md §7）
NOTE_SECTIONS_EN = ["TL;DR", "Why it matters", "How it works", "Key details and variants",
                    "Engineering practice and trade-offs", "Common misconceptions", "Interview angle",
                    "Hands-on", "References"]
Q_SECTIONS_EN = ["Question", "What it tests", "Key points", "Rubric", "Follow-ups", "Common mistakes"]
LANGS = ("zh", "en")                 # 命令行输出语言
TRANSLATION_LANGS = {"en"}           # 内容译文语言：<name>.<lang>.md
TRANSLATION_FIELDS = ["id", "lang", "title", "source_digest", "translated"]   # 译文 frontmatter 只允许这些字段
TRANSLATION_KINDS = {"note": "notes", "question": "questions", "exercise": "exercises"}


def today() -> date:
    override = os.environ.get("LAL_TODAY")
    return date.fromisoformat(override) if override else date.today()


# ---------------------------------------------------------------------------
# 输出语言（i18n）
# ---------------------------------------------------------------------------
LANG = "zh"            # 当前输出语言，由 main() 解析后设置
LANG_SOURCE = "default"   # cli / env / profile / default


def norm_lang(v):
    """把 zh / zh-CN / en_US / English / 中文 等写法归一为 LANGS 中的值；无法识别时返回 None。"""
    s = str(v or "").strip().lower()
    s = re.split(r"[-_]", s)[0] if s else s
    s = {"english": "en", "chinese": "zh", "中文": "zh", "英文": "en", "英语": "en", "cn": "zh"}.get(s, s)
    return s if s in LANGS else None


def pick_lang(cli=None, env=None, profile=None):
    """语言优先级：--lang > LAL_LANG > profile.language > zh。返回 (语言, 来源)。"""
    for src, v in (("cli", cli), ("env", env), ("profile", profile)):
        lang = norm_lang(v)
        if lang:
            return lang, src
    return "zh", "default"


def set_lang(lang: str, source: str = "cli"):
    global LANG, LANG_SOURCE
    LANG, LANG_SOURCE = (norm_lang(lang) or "zh"), source


def tx(zh: str, en: str) -> str:
    """按当前输出语言二选一：tx("中文", "English")。"""
    return en if LANG == "en" else zh


def both(zh: str, en: str) -> str:
    """语言未明确指定（无 --lang / LAL_LANG / profile.language）时同时给出中英文，用于建档前的提示。"""
    if LANG_SOURCE == "default":
        return f"{zh}\n{en}"
    return tx(zh, en)


def loc(obj, key: str = "title"):
    """取字段的本地化值：英文模式下优先 <key>_en，缺失时回退到中文字段。"""
    obj = obj or {}
    if LANG == "en" and obj.get(f"{key}_en"):
        return obj[f"{key}_en"]
    return obj.get(key)


def count_en(n, word: str) -> str:
    """英文计数：1 question / 2 questions。"""
    return f"{n} {word}" + ("" if n == 1 else "s")


def join_list(items) -> str:
    return tx("、", ", ").join(str(x) for x in items)


def body_digest(body: str) -> str:
    """译文 source_digest：原文正文（frontmatter 之后）逐行去掉行尾空白、去掉首尾空行后的 sha256 前 12 位。"""
    lines = [ln.rstrip() for ln in body.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:12]


_TRANSLATION_NAME = re.compile(r"^(.+)\.([a-z]{2})\.md$")


def translation_lang(p: Path):
    """文件名形如 <name>.<lang>.md 且 lang ∈ TRANSLATION_LANGS 时返回 lang，否则返回 None。"""
    m = _TRANSLATION_NAME.match(p.name)
    return m.group(2) if m and m.group(2) in TRANSLATION_LANGS else None


def translation_source(p: Path) -> Path:
    """译文对应的中文原文：去掉文件名中的 .<lang>。"""
    m = _TRANSLATION_NAME.match(p.name)
    return p.with_name(m.group(1) + ".md") if m else p


# ---------------------------------------------------------------------------
# YAML 子集解析器（规则见 docs/CONTENT_SPEC.md「YAML 书写约定」）
# 支持：注释、块映射、块序列、`- key: v` 序列中的映射、单行流式 [..] / {..}、
#       引号字符串、整数 / 浮点 / 布尔 / null、> 与 | 块标量。
# ---------------------------------------------------------------------------
class YAMLError(Exception):
    pass


def _strip_comment(s: str) -> str:
    i, q = 0, None
    while i < len(s):
        ch = s[i]
        if q:
            if q == '"' and ch == "\\":
                i += 2
                continue
            if ch == q:
                q = None
        elif ch in "\"'" and (i == 0 or s[i - 1] in " \t[{,:"):
            q = ch
        elif ch == "#" and (i == 0 or s[i - 1] in " \t"):
            return s[:i].rstrip()
        i += 1
    return s.rstrip()


_INT = re.compile(r"^[-+]?\d+$")
_FLOAT = re.compile(r"^[-+]?(\d+\.\d*|\.\d+)([eE][-+]?\d+)?$")


def _scalar(tok: str):
    t = tok.strip()
    if t == "":
        return None
    if t[0] == '"':
        try:
            return json.loads(t)
        except ValueError:
            raise YAMLError(f"双引号字符串格式错误：{t}")
    if t[0] == "'":
        if len(t) < 2 or t[-1] != "'":
            raise YAMLError(f"单引号字符串未闭合：{t}")
        return t[1:-1].replace("''", "'")
    if t in ("null", "Null", "NULL", "~"):
        return None
    if t in ("true", "True", "TRUE"):
        return True
    if t in ("false", "False", "FALSE"):
        return False
    if _INT.match(t):
        return int(t)
    if _FLOAT.match(t):
        return float(t)
    return t


def _ws(s: str, i: int) -> int:
    while i < len(s) and s[i] in " \t":
        i += 1
    return i


def _quoted_end(s: str, i: int) -> int:
    q, j = s[i], i + 1
    while j < len(s):
        if q == '"' and s[j] == "\\":
            j += 2
            continue
        if s[j] == q:
            if q == "'" and j + 1 < len(s) and s[j + 1] == "'":
                j += 2
                continue
            return j
        j += 1
    raise YAMLError(f"引号未闭合：{s}")


def _flow_token(s: str, i: int, stops: str):
    i = _ws(s, i)
    if i < len(s) and s[i] in "\"'":
        j = _quoted_end(s, i)
        return s[i:j + 1], j + 1
    j = i
    while j < len(s) and s[j] not in stops:
        j += 1
    return s[i:j].strip(), j


def _flow(s: str, i: int = 0):
    i = _ws(s, i)
    if i >= len(s):
        raise YAMLError(f"流式结构不完整：{s}")
    if s[i] == "[":
        out, i = [], i + 1
        while True:
            i = _ws(s, i)
            if i < len(s) and s[i] == "]":
                return out, i + 1
            v, i = _flow(s, i)
            out.append(v)
            i = _ws(s, i)
            if i < len(s) and s[i] == ",":
                i += 1
            elif i < len(s) and s[i] == "]":
                return out, i + 1
            else:
                raise YAMLError(f"列表缺少 ',' 或 ']'：{s}")
    if s[i] == "{":
        out, i = {}, i + 1
        while True:
            i = _ws(s, i)
            if i < len(s) and s[i] == "}":
                return out, i + 1
            k, i = _flow_token(s, i, ":,}")
            i = _ws(s, i)
            if i >= len(s) or s[i] != ":":
                raise YAMLError(f"映射缺少 ':'：{s}")
            v, i = _flow(s, i + 1)
            key = _scalar(k)
            out[key if isinstance(key, str) else str(key)] = v
            i = _ws(s, i)
            if i < len(s) and s[i] == ",":
                i += 1
            elif i < len(s) and s[i] == "}":
                return out, i + 1
            else:
                raise YAMLError(f"映射缺少 ',' 或 '}}'：{s}")
    tok, i = _flow_token(s, i, ",]}")
    return _scalar(tok), i


_KEY = re.compile(r"^([^\s\[\]{},#'\"][^:#]*?)\s*:(?:\s+(.*))?$")


def _split_key(c: str):
    if c[0] in "\"'":
        j = _quoted_end(c, 0)
        after = c[j + 1:].lstrip()
        if after.startswith(":") and (len(after) == 1 or after[1] in " \t"):
            return _scalar(c[:j + 1]), after[1:].strip()
        return None
    m = _KEY.match(c)
    return (m.group(1).strip(), (m.group(2) or "").strip()) if m else None


def _is_item(c: str) -> bool:
    return c == "-" or c.startswith("- ")


class _Block:
    def __init__(self, text: str):
        self.raw = text.replace("\t", "  ").split("\n")
        self.i = 0

    def peek(self):
        while self.i < len(self.raw):
            s = _strip_comment(self.raw[self.i])
            if s.strip():
                return len(s) - len(s.lstrip(" ")), s.strip()
            self.i += 1
        return None

    def node(self, min_ind: int):
        p = self.peek()
        if p is None or p[0] < min_ind:
            return None
        return self.seq(p[0]) if _is_item(p[1]) else self.map(p[0])

    def inline(self, rest: str):
        if rest[0] in "[{":
            v, j = _flow(rest, 0)
            if rest[j:].strip():
                raise YAMLError(f"第 {self.i} 行流式结构后有多余内容：{rest}")
            return v
        if rest[0] in "|>":
            raise YAMLError(f"第 {self.i} 行块标量位置不支持")
        return _scalar(rest)

    def seq(self, ind: int):
        out = []
        while True:
            p = self.peek()
            if p is None or p[0] != ind or not _is_item(p[1]):
                return out
            c = p[1]
            rest = c[1:].strip()
            if not rest:
                self.i += 1
                out.append(self.node(ind + 1))
            elif rest[0] not in "[{\"'" and _split_key(rest) is not None:
                col = ind + len(c) - len(rest)
                self.raw[self.i] = " " * col + rest
                out.append(self.map(col))
            else:
                self.i += 1
                out.append(self.inline(rest))

    def map(self, ind: int):
        out = {}
        while True:
            p = self.peek()
            if p is None or p[0] < ind:
                return out
            pi, c = p
            if pi > ind:
                raise YAMLError(f"第 {self.i + 1} 行缩进不正确：{c}")
            if _is_item(c):
                return out
            kv = _split_key(c)
            if kv is None:
                raise YAMLError(f"第 {self.i + 1} 行无法解析：{c}")
            k, rest = kv
            if k in out:
                raise YAMLError(f"第 {self.i + 1} 行重复的键：{k}")
            self.i += 1
            if rest == "":
                p2 = self.peek()
                if p2 and p2[0] == ind and _is_item(p2[1]):
                    out[k] = self.seq(ind)
                elif p2 and p2[0] > ind:
                    out[k] = self.node(p2[0])
                else:
                    out[k] = None
            elif rest[0] in "|>":
                out[k] = self.block_scalar(ind, rest)
            else:
                out[k] = self.inline(rest)

    def block_scalar(self, ind: int, header: str) -> str:
        style, chomp = header[0], header[1:].strip()
        lines, bind = [], None
        while self.i < len(self.raw):
            line = self.raw[self.i]
            if not line.strip():
                lines.append("")
                self.i += 1
                continue
            li = len(line) - len(line.lstrip(" "))
            if li <= ind or (bind is not None and li < bind):
                break
            bind = li if bind is None else bind
            lines.append(line[bind:].rstrip())
            self.i += 1
        while lines and lines[-1] == "":
            lines.pop()
        if style == "|":
            text = "\n".join(lines)
        else:
            paras, cur = [], []
            for ln in lines:
                if ln == "":
                    paras.append(" ".join(cur))
                    cur = []
                else:
                    cur.append(ln)
            paras.append(" ".join(cur))
            text = "\n".join(paras)
        return text if chomp == "-" else text + "\n"


def parse_yaml(text: str):
    b = _Block(text)
    v = b.node(0)
    if b.peek() is not None:
        raise YAMLError(f"第 {b.i + 1} 行无法解析（缩进或格式错误）")
    return v


def load_yaml(path: Path):
    return parse_yaml(path.read_text(encoding="utf-8"))


def load_frontmatter(path: Path):
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise YAMLError("缺少 frontmatter（文件需以 --- 开头）")
    end = text.find("\n---", 4)
    if end < 0:
        raise YAMLError("frontmatter 未闭合")
    meta = parse_yaml(text[4:end + 1]) or {}
    body = text[end + 4:].lstrip("\n")
    return meta, body


def sections(body: str):
    """返回 [(二级标题, 内容)]。"""
    out, title, buf = [], None, []
    for line in body.split("\n"):
        if line.startswith("## "):
            if title is not None:
                out.append((title, "\n".join(buf).strip()))
            title, buf = line[3:].strip(), []
        elif title is not None:
            buf.append(line)
    if title is not None:
        out.append((title, "\n".join(buf).strip()))
    return out


_RUBRIC_ROW = re.compile(r"^\|\s*(\d+)\s*\|(.+)\|\s*(\d+(?:\.\d+)?)\s*\|\s*$")


def rubric_rows(text: str):
    return [(m.group(2).strip(), float(m.group(3)))
            for m in (_RUBRIC_ROW.match(ln.strip()) for ln in text.split("\n")) if m]


# ---------------------------------------------------------------------------
# 内容仓库
# ---------------------------------------------------------------------------
class Repo:
    def __init__(self, root: Path = ROOT):
        self.root = root
        self.errors: list = []
        self.warnings: list = []
        self.topics: dict = {}
        self.domains: dict = {}
        self.sources: dict = {}
        self.roles: dict = {}
        self.paths: dict = {}
        self.notes: dict = {}
        self.questions: dict = {}
        self.exercises: dict = {}
        self.taxonomy: dict = {}
        # 译文：(kind, id, lang) → {meta, body, path, source}；kind ∈ note / question / exercise
        self.translations: dict = {}
        self._load()

    def rel(self, p: Path) -> str:
        return str(p.relative_to(self.root))

    def err(self, where, msg):
        self.errors.append(f"{where}: {msg}")

    def warn(self, where, msg):
        self.warnings.append(f"{where}: {msg}")

    def _safe(self, fn, path: Path):
        try:
            return fn(path)
        except (YAMLError, OSError) as e:
            self.err(self.rel(path), f"解析失败 — {e}")
            return None

    def _add_translation(self, kind: str, p: Path, lang: str):
        fm = self._safe(load_frontmatter, p)
        if not fm:
            return
        meta, body = fm
        # source_digest 按原始字符串读取：全数字的摘要（如 012345678901）会被 YAML 解析成整数并丢掉前导零
        raw = re.search(r"(?m)^source_digest:[ \t]*(.*)$", p.read_text(encoding="utf-8").split("\n---", 1)[0])
        if raw:
            meta["source_digest"] = _strip_comment(raw.group(1)).strip().strip("'\"") or None
        tid = meta.get("id") or f"<缺少id:{self.rel(p)}>"
        key = (kind, tid, lang)
        if key in self.translations:
            self.err(self.rel(p), f"译文重复：{tid}（{lang}）已在 {self.translations[key]['path']}")
            return
        self.translations[key] = {"meta": meta, "body": body, "path": self.rel(p), "lang": lang,
                                  "source": self.rel(translation_source(p))}

    def _load(self):
        r = self.root
        tax = self._safe(load_yaml, r / "curriculum/taxonomy.yaml") or {}
        self.taxonomy = tax
        for d in tax.get("domains") or []:
            self.domains[d["id"]] = d
            for t in d.get("topics") or []:
                if t["id"] in self.topics:
                    self.err("curriculum/taxonomy.yaml", f"主题 ID 重复：{t['id']}")
                self.topics[t["id"]] = dict(t, domain=d["id"])
        # 素材登记可以拆成多个文件：sources/registry.yaml（通用）+ sources/<domain>.yaml
        for sp in sorted((r / "sources").glob("*.yaml")):
            reg = self._safe(load_yaml, sp) or {}
            for s in reg.get("sources") or []:
                if s.get("id") in self.sources:
                    self.err(self.rel(sp), f"素材 ID 重复：{s.get('id')}")
                self.sources[s.get("id")] = dict(s, _file=self.rel(sp))
        for p in sorted((r / "curriculum/roles").glob("*.yaml")):
            d = self._safe(load_yaml, p)
            if d:
                self.roles[d["id"]] = dict(d, _path=self.rel(p))
        for p in sorted((r / "curriculum/paths").glob("*.yaml")):
            d = self._safe(load_yaml, p)
            if d:
                self.paths[d["id"]] = dict(d, _path=self.rel(p))
        for p in sorted((r / "knowledge").rglob("*.md")):
            if p.name.startswith("README."):
                continue
            if translation_lang(p):
                self._add_translation("note", p, translation_lang(p))
                continue
            fm = self._safe(load_frontmatter, p)
            if fm:
                meta, body = fm
                nid = meta.get("id") or f"<缺少id:{self.rel(p)}>"
                if nid in self.notes:
                    self.err(self.rel(p), f"知识点 ID 重复：{nid}")
                self.notes[nid] = {"meta": meta, "body": body, "path": self.rel(p)}
        for p in sorted((r / "questions").rglob("*.md")):
            if p.name.startswith("README."):
                continue
            if translation_lang(p):
                self._add_translation("question", p, translation_lang(p))
                continue
            fm = self._safe(load_frontmatter, p)
            if fm:
                meta, body = fm
                qid = meta.get("id") or f"<缺少id:{self.rel(p)}>"
                if qid in self.questions:
                    self.err(self.rel(p), f"题目 ID 重复：{qid}")
                self.questions[qid] = {"meta": meta, "body": body, "path": self.rel(p)}
        for p in sorted((r / "exercises").glob("*/*/README.md")):
            fm = self._safe(load_frontmatter, p)
            if fm:
                meta, body = fm
                self.exercises[meta.get("id") or self.rel(p)] = {"meta": meta, "body": body,
                                                                 "path": self.rel(p.parent)}
        for p in sorted((r / "exercises").glob("*/*/README.*.md")):
            if translation_lang(p):
                self._add_translation("exercise", p, translation_lang(p))

    def questions_for_topic(self, topic: str, primary_only=False):
        out = []
        for qid, q in self.questions.items():
            ts = q["meta"].get("topics") or []
            if q["meta"].get("status") == "deprecated":
                continue
            if (ts[:1] if primary_only else ts).count(topic):
                out.append(qid)
        return out

    def topic_title(self, tid: str) -> str:
        """按当前输出语言返回主题标题（英文模式用 taxonomy 中的 title_en）。"""
        return loc(self.topics.get(tid)) or tid

    def topic_title_en(self, tid: str):
        return (self.topics.get(tid) or {}).get("title_en")

    def source_of(self, kind: str, cid: str):
        return {"note": self.notes, "question": self.questions, "exercise": self.exercises}[kind].get(cid)

    def translation(self, kind: str, cid: str, lang: str = "en"):
        return self.translations.get((kind, cid, lang))

    def is_stale(self, tr: dict, kind: str, cid: str) -> bool:
        src = self.source_of(kind, cid)
        return bool(src) and str(tr["meta"].get("source_digest") or "") != body_digest(src["body"])

    def title_en(self, kind: str, cid: str):
        """题目 / 知识点 / 实验的英文标题：取英文译文的 title，没有译文时为 None。"""
        tr = self.translation(kind, cid, "en")
        return (tr or {}).get("meta", {}).get("title") or None

    def content_title(self, kind: str, cid: str):
        """按当前输出语言返回题目 / 知识点 / 实验的标题：英文模式下有译文用译文标题，否则用中文标题。"""
        src = self.source_of(kind, cid)
        zh = (src or {}).get("meta", {}).get("title")
        if LANG == "en":
            return self.title_en(kind, cid) or zh
        return zh

    def translation_path(self, kind: str, cid: str, lang: str = "en"):
        tr = self.translation(kind, cid, lang)
        return tr["path"] if tr else None


# ---------------------------------------------------------------------------
# 学习者状态
# ---------------------------------------------------------------------------
def learner_dir() -> Path:
    return ROOT / "learner"


def load_profile():
    p = learner_dir() / "profile.yaml"
    if not p.exists():
        return None
    return load_yaml(p) or {}


def load_events():
    p = learner_dir() / "events.jsonl"
    out = []
    if not p.exists():
        return out
    for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            out.append(json.loads(line))
        except ValueError:
            print(tx(f"警告：events.jsonl 第 {n} 行不是合法 JSON，已跳过",
                    f"Warning: line {n} of events.jsonl is not valid JSON; skipped"), file=sys.stderr)
    return out


def _sm2(item: dict, score: float, day: date):
    q = int(5 * score + 0.5)
    if q < 3:
        item["reps"], item["interval"] = 0, 1
    else:
        item["reps"] += 1
        if item["reps"] == 1:
            item["interval"] = 1
        elif item["reps"] == 2:
            item["interval"] = 3
        else:
            item["interval"] = max(1, round(item["interval"] * item["ease"]))
    item["ease"] = round(max(1.3, item["ease"] + 0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)), 3)
    item["due"] = (day + timedelta(days=item["interval"])).isoformat()
    item["last"] = day.isoformat()
    item["last_score"] = round(score, 3)


def skipped_topics(events) -> set:
    """用户声明已掌握、暂不学习的主题（skip / unskip 事件）。"""
    out: set = set()
    for e in sorted(events, key=lambda x: x.get("ts", "")):
        if e.get("mode") == "skip":
            out |= set(e.get("topics") or [])
        elif e.get("mode") == "unskip":
            out -= set(e.get("topics") or [])
    return out


def compute_state(events):
    """掌握度与复习排期的唯一实现。规则见 docs/ARCHITECTURE.md §9。"""
    mastery, queue = {}, {}
    for e in sorted(events, key=lambda x: x.get("ts", "")):
        if e.get("score") is None:
            continue
        s = max(0.0, min(1.0, float(e.get("score", 0))))
        d = int(e.get("difficulty") or 3)
        evidence = 5 * s * min(1.0, (d + 1) / 4)
        day = date.fromisoformat(e.get("ts", today().isoformat())[:10])
        for idx, t in enumerate(e.get("topics") or []):
            primary = idx == 0
            st = mastery.get(t)
            if st is None:
                st = {"score": 0.0, "last_seen": day.isoformat(), "evidence_count": 0, "primary_count": 0}
                mastery[t] = st
            if primary and st["primary_count"] == 0:
                # 第一次直接考察该主题：以该次为准，上限 4（满分需要重复验证）
                st["score"] = round(min(4.0, evidence), 2)
            elif st["evidence_count"] == 0:
                st["score"] = round(0.5 * min(4.0, evidence), 2)
            else:
                a = 0.4 if primary else 0.2
                st["score"] = round((1 - a) * st["score"] + a * evidence, 2)
            st["evidence_count"] += 1
            st["primary_count"] += 1 if primary else 0
            st["last_seen"] = max(st["last_seen"], day.isoformat())
        qid = e.get("question_id") or ""
        # 入学测评只用来估计掌握度，题目要等主题学过之后才进入复习
        if qid and not qid.startswith("adhoc") and e.get("mode") != "placement":
            item = queue.setdefault(qid, {"ease": 2.5, "reps": 0, "interval": 0})
            # 同一天重复作答（如学完即被面试问到）不再拉长间隔，只有答错才重置
            if item.get("last") != day.isoformat() or int(5 * s + 0.5) < 3:
                _sm2(item, s, day)
    return mastery, queue


def is_met(mastery: dict, topic: str, target: float) -> bool:
    """主题是否达标：有效掌握度 ≥ 目标；目标 ≥ 3 时还要求至少两次直接考察，避免一次答好就跳过学习。"""
    st = mastery.get(topic) or {}
    if effective(mastery, topic) < target:
        return False
    return target < 3 or st.get("primary_count", 0) >= 2


def effective(mastery: dict, topic: str) -> float:
    st = mastery.get(topic)
    if not st:
        return 0.0
    days = (today() - date.fromisoformat(st["last_seen"])).days
    m = st["score"]
    if days > 30:
        m *= 0.9 ** ((days - 30) / 30)
    return round(m, 2)


def write_state(mastery, queue):
    d = learner_dir()
    (d / "mastery.json").write_text(json.dumps({"topics": mastery}, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8")
    (d / "review-queue.json").write_text(json.dumps({"items": queue}, ensure_ascii=False, indent=2) + "\n",
                                         encoding="utf-8")


def role_targets(repo: Repo, role_id: str, seniority: str):
    role = repo.roles.get(role_id)
    if not role:
        raise SystemExit(tx(f"未知岗位：{role_id}（可选：{', '.join(repo.roles)}）",
                           f"Unknown role: {role_id} (available: {', '.join(repo.roles)})"))
    adj = SENIORITY_ADJ.get(seniority or "mid", 0.0)
    targets, weights = {}, {}
    for r in role.get("requirements") or []:
        targets[r["topic"]] = max(0.0, min(5.0, r["target"] + adj))
        weights[r["topic"]] = r.get("weight", "medium")
    return role, targets, weights


def need_profile():
    prof = load_profile()
    if prof is None or not prof.get("onboarded"):
        raise SystemExit(both("尚未完成建档：按 playbooks/_shared.md §1 建档（完成后 profile.yaml 中 onboarded: true）",
                              "Not onboarded yet: create the learner profile as described in playbooks/_shared.md §1 "
                              "(profile.yaml must then contain onboarded: true)"))
    return prof


def resolve_path(repo: Repo, prof: dict, path_id: str | None = None):
    """返回 (path_id, path)。没有可用路径时，按岗位能力模型生成一条临时路径。"""
    path_id = path_id or prof.get("active_path")
    if path_id in repo.paths:
        return path_id, repo.paths[path_id]
    role = repo.roles.get(prof.get("target_role"))
    if not role:
        return None, None
    order = {t: i for i, t in enumerate(repo.topics)}
    reqs = sorted(role.get("requirements") or [],
                  key=lambda r: ((repo.topics.get(r["topic"]) or {}).get("level", "L9"),
                                 -WEIGHTS.get(r.get("weight"), 2), order.get(r["topic"], 999)))
    derived = {"id": f"derived:{role['id']}", "for_role": role["id"],
               "stages": [{"name": f"{role.get('title')} 能力要求（按岗位模型自动排序）",
                           "name_en": f"{role.get('title_en') or role.get('title')} requirements "
                                      f"(auto-ordered from the role model)",
                           "topics": [r["topic"] for r in reqs]}]}
    return derived["id"], derived


def emit(obj, as_json: bool, text: str):
    print(json.dumps(obj, ensure_ascii=False, indent=2) if as_json else text)


# ---------------------------------------------------------------------------
# 学习者命令
# ---------------------------------------------------------------------------
def cmd_init(args):
    d = learner_dir()
    created = []
    for sub in ("sessions", "workspace"):
        (d / sub).mkdir(parents=True, exist_ok=True)
    for src in sorted((ROOT / "templates/learner").iterdir()):
        dst = d / src.name
        if not dst.exists():
            shutil.copy(src, dst)
            created.append(str(dst.relative_to(ROOT)))
            if src.name == "profile.yaml" and LANG_SOURCE in ("cli", "env") and LANG != "zh":
                # 用 --lang / LAL_LANG 指定语言建档时，把语言写入新建的档案
                txt = dst.read_text(encoding="utf-8")
                dst.write_text(re.sub(r"(?m)^language:[ \t]*zh\b", f"language: {LANG}", txt, count=1),
                               encoding="utf-8")
    print(tx("已创建：", "Created: ") + (join_list(created) if created else
                                      tx("无（档案已存在，未覆盖任何文件）", "nothing (profile already exists; no files overwritten)")))


def _next_info(repo: Repo, prof: dict, mastery: dict, events, path_id: str | None = None):
    path_id, path = resolve_path(repo, prof, path_id)
    if not path:
        return {"error": tx(f"未知路径 {path_id or prof.get('active_path')}，且无法按岗位生成路径",
                           f"Unknown path {path_id or prof.get('active_path')}, and no path can be derived from the role")}
    role_id = path.get("for_role") or prof.get("target_role")
    _, targets, _ = role_targets(repo, role_id, prof.get("seniority"))
    skipped = skipped_topics(events)
    found = None
    for idx, stage in enumerate(path.get("stages") or [], 1):
        for t in stage.get("topics") or []:
            target = targets.get(t, 3.0)
            m = effective(mastery, t)
            if is_met(mastery, t, target) or t in skipped:
                continue
            note = repo.notes.get(t)
            if found:
                if note:   # 当前主题没有知识点时，给出路径中下一个有知识点的主题作为备选
                    found["next_with_note"] = {"topic": t, "title": repo.topics[t].get("title"),
                                               "title_en": repo.topic_title_en(t), "stage": idx,
                                               "note": note["path"], "note_en": repo.translation_path("note", t)}
                    return found
                continue
            prereqs = (note or {}).get("meta", {}).get("prerequisites") or []
            found = {
                "kind": "topic", "path": path_id, "stage": idx, "stage_name": stage.get("name"),
                "stage_name_en": stage.get("name_en"),
                "topic": t, "title": (repo.topics.get(t) or {}).get("title") or t,
                "title_en": repo.topic_title_en(t), "level": (repo.topics.get(t) or {}).get("level"),
                "mastery": m, "target": target,
                "note": note["path"] if note else None,
                "note_en": repo.translation_path("note", t),
                "note_status": note["meta"].get("status") if note else None,
                "questions": len(repo.questions_for_topic(t)),
                "weak_prereqs": [p for p in prereqs if p in mastery and p not in skipped and effective(mastery, p) < 2],
                "unknown_prereqs": [p for p in prereqs if p not in mastery and p not in skipped],
            }
            if note:
                return found
        if found:
            continue
        cp = stage.get("checkpoint") or {}
        tag = f"{path_id}#{idx}"
        all_skipped = all(t in skipped for t in stage.get("topics") or [])
        if cp and not all_skipped and not _checkpoint_passed(events, tag, cp):
            return {"kind": "checkpoint", "path": path_id, "stage": idx, "stage_name": stage.get("name"),
                    "stage_name_en": stage.get("name_en"), "stage_tag": tag, "questions": cp.get("questions", 5), "pass": cp.get("pass", 0.6),
                    "topics": stage.get("topics") or []}
    return found or {"kind": "done", "path": path_id}


def _checkpoint_passed(events, tag: str, cp: dict) -> bool:
    by_session: dict = {}
    for e in events:
        if e.get("mode") == "checkpoint" and e.get("stage") == tag:
            by_session.setdefault(e.get("session"), []).append(float(e.get("score", 0)))
    need, bar = int(cp.get("questions", 5)), float(cp.get("pass", 0.6))
    return any(len(v) >= need and sum(v) / len(v) >= bar for v in by_session.values())


def cmd_status(args):
    prof = load_profile()
    if prof is None or not prof.get("onboarded"):
        print(both("尚未完成建档。运行 /learn 或 /interview 开始（会先建立学习者档案）。",
                   "Not onboarded yet. Run /learn or /interview to start (a learner profile is created first)."))
        return
    repo = Repo()
    events = load_events()
    mastery, queue = compute_state(events)
    role = repo.roles.get(prof.get("target_role")) or {}
    role_title = loc(role) or prof.get("target_role")
    lines = [tx(f"目标：{role_title}（{prof.get('seniority', 'mid')}）",
                f"Target: {role_title} ({prof.get('seniority', 'mid')})")]
    td = prof.get("target_date")
    if td:
        left = (date.fromisoformat(str(td)) - today()).days
        lines[0] += tx(f" · 面试日 {td}（剩 {left} 天）", f" · interview on {td} ({left} days left)")
    nxt = _next_info(repo, prof, mastery, events)
    if nxt.get("kind") == "topic":
        stage, title = loc(nxt, "stage_name"), loc(nxt)
        lines.append(tx(f"下一步：{stage} · {nxt['topic']} {title}（掌握度 {nxt['mastery']} → 目标 {nxt['target']}）",
                        f"Next: {stage} · {nxt['topic']} {title} (mastery {nxt['mastery']} → target {nxt['target']})"))
    elif nxt.get("kind") == "checkpoint":
        stage = loc(nxt, "stage_name")
        lines.append(tx(f"下一步：{stage} 阶段检查点（{nxt['questions']} 题，通过线 {nxt['pass']}）",
                        f"Next: stage checkpoint for {stage} ({count_en(nxt['questions'], 'question')}, pass mark {nxt['pass']})"))
    elif nxt.get("kind") == "done":
        lines.append(tx("学习路径已全部完成，建议以模拟面试为主。",
                        "Learning path complete — focus on mock interviews from here."))
    else:
        lines.append(tx(f"路径异常：{nxt.get('error')}", f"Path problem: {nxt.get('error')}"))
    due = [q for q, it in queue.items() if it["due"] <= today().isoformat()]
    answers = [e for e in events if e.get("score") is not None]
    last = max((e.get("ts", "") for e in answers), default="")
    lines.append(tx(f"待复习：{len(due)} 题 · 累计作答 {len(answers)} 次" + (f" · 最近一次 {last[:10]}" if last else ""),
                    f"Due for review: {len(due)} · answers so far: {len(answers)}" +
                    (f" · last answer {last[:10]}" if last else "")))
    print("\n".join(lines))


def cmd_find(args):
    repo = Repo()
    q = args.query.strip().lower()
    hits = []
    for tid, tp in repo.topics.items():
        note = repo.notes.get(tid)
        meta = note["meta"] if note else {}
        fields = [tp.get("title", ""), tp.get("title_en") or "", repo.title_en("note", tid) or ""] + \
            list(meta.get("tags") or []) + list(meta.get("aliases") or [])
        score = 100 if tid.lower() == q else 60 if q in tid.lower() else 0
        score = max(score, 50 if any(q in str(f).lower() for f in fields if f) else 0)
        if not score and note and q in note["body"].lower():
            score = 10
        if not score and q in str((repo.translation("note", tid) or {}).get("body", "")).lower():
            score = 10
        if score:
            hits.append({"score": score, "kind": "topic", "id": tid, "title": tp.get("title"),
                         "title_en": tp.get("title_en"), "level": tp.get("level"),
                         "note": note["path"] if note else None, "note_en": repo.translation_path("note", tid)})
    for qid, qq in repo.questions.items():
        meta = qq["meta"]
        titles = [str(meta.get("title", "")), repo.title_en("question", qid) or ""]
        score = 100 if qid.lower() == q else 40 if any(q in x.lower() for x in titles if x) else 0
        if score:
            hits.append({"score": score, "kind": "question", "id": qid, "title": meta.get("title"),
                         "title_en": repo.title_en("question", qid), "path": qq["path"],
                         "path_en": repo.translation_path("question", qid)})
    hits.sort(key=lambda h: -h["score"])
    hits = hits[: args.limit]

    def line(h):
        out = f"[{h['kind']}] {h['id']}  {loc(h)}" + (tx("  ← 精确匹配", "  ← exact match") if h["score"] == 100 else "")
        if h["kind"] == "question":
            return out
        if not h["note"]:
            return out + f"  ({h['level']}, " + tx("暂无知识点", "no note yet") + ")"
        if LANG == "en":
            return out + f"  ({h['level']}, note {h['note']}" + \
                (f", English {h['note_en']}" if h["note_en"] else "") + ")"
        return out + f"  ({h['level']}, 知识点 {h['note']})"

    text = "\n".join(line(h) for h in hits) or tx("没有匹配结果", "No matches")
    emit(hits, args.json, text)


def _note_ref(repo: Repo, tid: str, missing: str):
    """知识点路径；英文模式下附上英文译文路径（有译文时）或说明没有译文。"""
    note = repo.notes.get(tid)
    if not note:
        return missing
    if LANG != "en":
        return note["path"]
    tr = repo.translation("note", tid)
    if not tr:
        return f"{note['path']} (no English translation yet)"
    return f"{note['path']} (English: {tr['path']}" + (", stale" if repo.is_stale(tr, "note", tid) else "") + ")"


def cmd_next(args):
    prof = need_profile()
    repo = Repo()
    events = load_events()
    mastery, _ = compute_state(events)
    info = _next_info(repo, prof, mastery, events, args.path)
    if info.get("kind") == "topic":
        stage, title = loc(info, "stage_name"), loc(info)
        note = _note_ref(repo, info["topic"], tx("暂无（按 _shared.md §6 处理）", "none yet (see _shared.md §6)"))
        text = tx(f"{stage} → {info['topic']} {title}\n"
                  f"掌握度 {info['mastery']} / 目标 {info['target']} · 知识点：{note} · 题目 {info['questions']} 道",
                  f"{stage} → {info['topic']} {title}\n"
                  f"mastery {info['mastery']} / target {info['target']} · note: {note} · {count_en(info['questions'], 'question')}")
        if info["weak_prereqs"]:
            text += tx("\n薄弱前置：", "\nWeak prerequisites: ") + ", ".join(info["weak_prereqs"])
        if info["unknown_prereqs"]:
            text += tx("\n未记录的前置：", "\nPrerequisites with no record yet: ") + ", ".join(info["unknown_prereqs"])
        alt = info.get("next_with_note")
        if alt:
            text += tx(f"\n备选（路径中下一个有知识点的主题）：{alt['topic']} {alt['title']}（第 {alt['stage']} 阶段）",
                       f"\nAlternative (next topic on the path that has a note): {alt['topic']} {loc(alt)} "
                       f"(stage {alt['stage']})")
    elif info.get("kind") == "checkpoint":
        stage = loc(info, "stage_name")
        text = tx(f"{stage} 的主题均已达标 → 进行阶段检查点：{info['questions']} 题，"
                  f"平均分 ≥ {info['pass']} 通过（记录时使用 --stage {info['stage_tag']}）",
                  f"All topics in {stage} meet their targets → run the stage checkpoint: {count_en(info['questions'], 'question')}, "
                  f"pass with an average ≥ {info['pass']} (record with --stage {info['stage_tag']})")
    else:
        text = info.get("error") or tx("路径已完成", "Path complete")
    emit(info, args.json, text)


def _alloc(n: int, mix: dict):
    raw = {k: n * float(v) for k, v in mix.items()}
    out = {k: int(v) for k, v in raw.items()}
    for k in sorted(raw, key=lambda k: -(raw[k] - int(raw[k])))[: n - sum(out.values())]:
        out[k] += 1
    return out


def cmd_pick(args):
    prof = need_profile()
    repo = Repo()
    events = load_events()
    mastery, _ = compute_state(events)
    role_id = args.role or prof.get("target_role")
    role, targets, weights = role_targets(repo, role_id, prof.get("seniority"))
    start = SENIORITY_START.get(prof.get("seniority") or "mid", 3)
    last_asked: dict = {}
    for e in events:
        qid = e.get("question_id")
        if qid:
            last_asked[qid] = max(last_asked.get(qid, ""), e.get("ts", "")[:10])
    focus = [f.strip() for f in (args.focus or "").split(",") if f.strip()]
    bad = [f for f in focus if not any(t == f or t.startswith(f + ".") for t in repo.topics)]
    if bad:
        raise SystemExit(tx(f"--focus 中没有对应的主题或领域：{bad}（可用 `lal.py find <关键词>` 查找）",
                            f"No topic or domain matches --focus: {bad} (search with `lal.py find <keyword>`)"))

    def in_focus(t):
        return not focus or any(t == f or t.startswith(f + ".") for f in focus)

    def gap(t):
        return max(0.0, targets.get(t, 0.0) - effective(mastery, t))

    cands, recent_excluded = [], 0
    for qid, q in repo.questions.items():
        m = q["meta"]
        ts = m.get("topics") or []
        if m.get("status") == "deprecated" or not ts or not in_focus(ts[0]):
            continue
        if m.get("roles") and role_id not in m["roles"]:
            continue
        if args.max_time and (m.get("time_min") or 0) > args.max_time:
            continue
        if args.max_difficulty and (m.get("difficulty") or 3) > args.max_difficulty:
            continue
        la = last_asked.get(qid)
        days = (today() - date.fromisoformat(la)).days if la else None
        if days is not None and days < 7:
            recent_excluded += 1   # 7 天内任何模式下答过的题都不再出（避免背答案）
            continue
        pr = 3 * gap(ts[0]) + INTERVIEW_WEIGHT.get(m.get("interview_weight"), 1)
        pr += 1 if days is None or days >= 14 else 0
        # slot：配额中的题型（scenario 计入 concept 配额）；type：题目本身的题型
        cand = {"id": qid, "path": q["path"], "title": m.get("title"),
                "title_en": repo.title_en("question", qid), "path_en": repo.translation_path("question", qid),
                "topic": ts[0],
                "type": m.get("type"), "slot": "concept" if m.get("type") == "scenario" else m.get("type"),
                "difficulty": m.get("difficulty"), "time_min": m.get("time_min"),
                "status": m.get("status"), "priority": round(pr, 2), "last_asked": la}
        if m.get("exercise"):
            cand["exercise"] = m["exercise"]
        cands.append(cand)
    cands.sort(key=lambda c: (-c["priority"], abs((c["difficulty"] or 3) - start)))

    mix = role.get("interview_mix") or {"concept": 1}
    if args.type != "mixed":
        mix = {args.type: 1}
    slots = _alloc(args.n, mix)
    has_coding_q = any(c["slot"] == "coding" for c in cands)
    has_ex = bool([e for e in repo.exercises.values() if any(in_focus(t) for t in e["meta"].get("topics") or [])])
    if not has_coding_q and not has_ex:
        slots["concept"] = slots.get("concept", 0) + slots.pop("coding", 0)
    selected, used, shortage = [], set(), {}
    # 没有简历项目时，项目深挖改用题库中的通用项目题（type: project）；coding 优先从题库抽实战题
    bank_types = ["concept", "design", "coding"] + ([] if prof.get("resume_projects") else ["project"])

    def take(qtype, k):
        # 同一场尽量不出主主题相同的题；不够时再放宽
        picked, seen = [], {c["topic"] for c in selected}
        for strict in (True, False):
            for c in cands:
                if len(picked) >= k:
                    break
                if c["slot"] != qtype or c["id"] in used or c in picked:
                    continue
                if strict and c["topic"] in seen:
                    continue
                picked.append(c)
                seen.add(c["topic"])
        return picked

    for qtype in bank_types:
        pool = take(qtype, slots.get(qtype, 0))
        selected += pool
        used |= {c["id"] for c in pool}
        if slots.get(qtype, 0) > len(pool) and qtype != "project":
            shortage[qtype] = slots[qtype] - len(pool)
    # coding 题库不足且有对应实验时，剩余配额转为 coding_slots 从 exercises/ 抽选
    coding_slots = 0
    if shortage.get("coding", 0) > 0 and has_ex:
        coding_slots = shortage.pop("coding")
    # project_slots：仍需基于简历现场出题的项目深挖题数；没有简历时，题库不够的部分改为临时概念题
    project_slots = slots.get("project", 0) - sum(1 for c in selected if c["slot"] == "project")
    if not prof.get("resume_projects") and project_slots > 0:
        shortage["concept"] = shortage.get("concept", 0) + project_slots
        project_slots = 0
    reserve = [c for c in cands if c["id"] not in used][: args.n]
    gap_topics = sorted((t for t in targets if in_focus(t) and gap(t) > 0),
                        key=lambda t: -(gap(t) * WEIGHTS.get(weights.get(t), 2)))
    thin = [t for t in gap_topics if not repo.questions_for_topic(t, primary_only=True)]
    adhoc = []
    for qtype, k in shortage.items():
        # 设计题优先从 sysdesign.* 中补，其它类型从差距最大且题库为空的主题中补
        pool = [t for t in thin if t.startswith("sysdesign.")] if qtype == "design" else []
        pool += [t for t in thin if t not in pool]
        # 题库都不为空时，退回到差距最大的主题；再不够就用范围内岗位要求的主题，最后是范围内的全部主题
        pool += [t for t in gap_topics if t not in pool]
        pool += [t for t in targets if in_focus(t) and t not in pool]
        pool += [t for t in repo.topics if in_focus(t) and t not in pool]
        used_topics = [a["topic"] for a in adhoc]
        pool = [t for t in pool if t not in used_topics] + [t for t in pool if t in used_topics]
        # 主题不够时循环使用，保证每个缺口都有一个主题
        chosen = [pool[i % len(pool)] for i in range(k)] if pool else []
        adhoc += [{"type": qtype, "topic": t, "title": (repo.topics.get(t) or {}).get("title") or t,
                   "title_en": repo.topic_title_en(t), "gap": round(gap(t), 2),
                   "note": (repo.notes.get(t) or {}).get("path")} for t in chosen]
    result = {"role": role_id, "start_difficulty": start, "slots": slots, "selected": selected,
              "reserve": reserve, "adhoc_needed": sum(shortage.values()), "adhoc": adhoc,
              "project_slots": max(0, project_slots), "coding_slots": coding_slots,
              "recent_excluded": recent_excluded}
    lines = [tx(f"岗位 {role_id} · 起始难度 {start} · 题型配额 {slots}",
                f"Role {role_id} · starting difficulty {start} · type quota {slots}") +
             (tx(f" · 已排除 7 天内答过的 {recent_excluded} 题",
                 f" · excluded {count_en(recent_excluded, 'question')} answered in the last 7 days") if recent_excluded else "")]
    lines += [tx(f"  选中 {c['id']} [{c['type']}/D{c['difficulty']}] {c['title']} (优先级 {c['priority']})",
                 f"  picked {c['id']} [{c['type']}/D{c['difficulty']}] {c['title_en'] or c['title']} "
                 f"(priority {c['priority']})")
              for c in selected]
    if result["adhoc_needed"]:
        lines.append(tx(f"题库不足 {result['adhoc_needed']} 题 → 临时出题：",
                        f"Question bank short by {result['adhoc_needed']} → write ad-hoc questions: ") +
                     join_list(f"[{a['type']}] {a['topic']}" for a in adhoc))
    if result["project_slots"]:
        lines.append(tx(f"项目深挖 {result['project_slots']} 题（基于 profile.resume_projects 现场出题）",
                        f"Project deep dive: {result['project_slots']} (write them on the spot from "
                        f"profile.resume_projects)"))
    if result["coding_slots"]:
        lines.append(tx(f"编码 {result['coding_slots']} 题（从 exercises/ 选择）",
                        f"Coding: {result['coding_slots']} (choose from exercises/)"))
    emit(result, args.json, "\n".join(lines))


def cmd_record(args):
    prof = need_profile()
    repo = Repo()
    if args.mode not in MODES:
        raise SystemExit(tx(f"--mode 必须是 {sorted(MODES)} 之一", f"--mode must be one of {sorted(MODES)}"))
    if not 0 <= args.score <= 1:
        raise SystemExit(tx("--score 必须在 0 到 1 之间", "--score must be between 0 and 1"))
    score = min(args.score, 0.7) if args.hinted else args.score
    q = repo.questions.get(args.question) if args.question else None
    if args.question and not args.question.startswith("adhoc") and not q:
        raise SystemExit(tx(f"未知题目：{args.question}（临时题请用 --question adhoc --title … --topics … --difficulty …）",
                            f"Unknown question: {args.question} (for ad-hoc questions use "
                            f"--question adhoc --title … --topics … --difficulty …)"))
    if not q and not args.title:
        raise SystemExit(tx("临时题必须用 --title 写明题目原文（用于错题本和复习）",
                            "Ad-hoc questions need --title with the question text (used for the mistake log and review)"))
    topics = [t.strip() for t in (args.topics or "").split(",") if t.strip()] or \
        list((q or {}).get("meta", {}).get("topics") or [])
    if not topics:
        raise SystemExit(tx("缺少 --topics", "Missing --topics"))
    unknown = [t for t in topics if t not in repo.topics]
    if unknown:
        raise SystemExit(tx(f"未登记的主题：{unknown}", f"Unregistered topics: {unknown}"))
    difficulty = args.difficulty or (q or {}).get("meta", {}).get("difficulty") or 3
    now = datetime.now().astimezone()
    if os.environ.get("LAL_TODAY"):
        now = datetime.combine(today(), now.timetz())
    ev = {"ts": now.isoformat(timespec="seconds"), "mode": args.mode,
          "session": args.session or f"{today().isoformat()}-{args.mode}",
          "question_id": args.question or "adhoc", "qtype": args.type or (q or {}).get("meta", {}).get("type") or "concept",
          "topics": topics, "difficulty": int(difficulty), "score": round(score, 3)}
    if args.dims:
        a, d, s, t = (int(x) for x in args.dims.split(","))
        ev["dims"] = {"accuracy": a, "depth": d, "structure": s, "tradeoffs": t}
    if args.hinted:
        ev["hinted"] = True
    if args.stage:
        ev["stage"] = args.stage
    if args.title:
        ev["title"] = args.title
    miscon = [m.strip() for m in (args.misconceptions or "").split("|") if m.strip()]
    missed = [m.strip() for m in (args.missed or "").split("|") if m.strip()]
    if miscon:
        ev["misconceptions"] = miscon
    d = learner_dir()
    before, _ = compute_state(load_events())
    with open(d / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    mastery, queue = compute_state(load_events())
    write_state(mastery, queue)
    mistakes_path = d / "mistakes.md"
    header = f"## {today().isoformat()} · {ev['question_id']} · "
    already = mistakes_path.exists() and ev["question_id"] != "adhoc" and header in mistakes_path.read_text(encoding="utf-8")
    log_mistake = score < 0.6 and args.mode != "placement" and not already
    if log_mistake:
        title = args.title or (repo.content_title("question", ev["question_id"]) if q else None) or \
            tx("临时题", "Ad-hoc question")
        entry = [f"\n{header}{title}" + tx(f"（{score:.2f}）", f" ({score:.2f})"),
                 tx("- 主题：", "- Topics: ") + ", ".join(topics) +
                 "".join(f" → `{(repo.notes.get(t) or {}).get('path')}`" for t in topics[:1] if repo.notes.get(t))]
        entry += [tx("- 遗漏：", "- Missed: ") + x for x in missed] + \
            [tx("- 误区：", "- Misconception: ") + x for x in miscon]
        with open(d / "mistakes.md", "a", encoding="utf-8") as f:
            f.write("\n".join(entry) + "\n")
    parts = []
    for t in topics:
        old = (before.get(t) or {}).get("score", 0.0)
        new = mastery[t]["score"]
        parts.append(f"{t} {old:.1f}→{new:.1f}")
    due = queue.get(ev["question_id"], {}).get("due")
    print(tx(f"已记录 {ev['question_id']} 得分 {score:.2f} · 掌握度 ", f"Recorded {ev['question_id']} score {score:.2f} · mastery ") +
          tx("，", ", ").join(parts) + (tx(f" · 下次复习 {due}", f" · next review {due}") if due else "") +
          (tx(" · 已加入错题本", " · added to the mistake log") if log_mistake else ""))


def cmd_topic(args):
    """单个主题的概况：知识点、前置主题的掌握情况、题目与实验、当前岗位的目标。"""
    prof = need_profile()
    repo = Repo()
    if args.topic not in repo.topics:
        raise SystemExit(tx(f"未登记的主题：{args.topic}（可用 `lal.py find <关键词>` 查找）",
                            f"Unregistered topic: {args.topic} (search with `lal.py find <keyword>`)"))
    events = load_events()
    mastery, _ = compute_state(events)
    skipped = skipped_topics(events)
    _, targets, _ = role_targets(repo, prof.get("target_role"), prof.get("seniority"))
    tid = args.topic
    note = repo.notes.get(tid)
    target = targets.get(tid, 3.0)
    tr = repo.translation("note", tid)

    def state(x):
        st = mastery.get(x)
        return "skipped" if x in skipped else ("none" if not st else ("weak" if effective(mastery, x) < 2 else "ok"))

    prereqs = [{"topic": p, "title": (repo.topics.get(p) or {}).get("title") or p, "title_en": repo.topic_title_en(p),
                "mastery": effective(mastery, p), "state": state(p), "has_note": p in repo.notes}
               for p in ((note or {}).get("meta", {}).get("prerequisites") or [])]
    info = {"topic": tid, "title": repo.topics[tid].get("title"), "title_en": repo.topic_title_en(tid),
            "level": repo.topics[tid].get("level"),
            "note": note["path"] if note else None, "note_status": note["meta"].get("status") if note else None,
            "note_en": tr["path"] if tr else None, "note_en_stale": repo.is_stale(tr, "note", tid) if tr else None,
            "mastery": effective(mastery, tid), "target": target, "met": is_met(mastery, tid, target),
            "skipped": tid in skipped, "prerequisites": prereqs,
            "questions": repo.questions_for_topic(tid, primary_only=True),
            "exercises": [eid for eid, e in repo.exercises.items() if tid in (e["meta"].get("topics") or [])]}
    if LANG == "en":
        label = {"ok": "mastered", "weak": "weak", "none": "no record", "skipped": "skipped"}
        text = (f"{tid} {repo.topic_title(tid)} ({info['level']}) · mastery {info['mastery']} / target {target}"
                f"{' · met' if info['met'] else ''}\nnote: {_note_ref(repo, tid, 'none yet')}"
                f" · {count_en(len(info['questions']), 'question')} · exercises: {', '.join(info['exercises']) or 'none'}")
        if prereqs:
            text += "\nPrerequisites: " + ", ".join(f"{p['topic']} ({label[p['state']]})" for p in prereqs)
    else:
        label = {"ok": "已掌握", "weak": "薄弱", "none": "无记录", "skipped": "已跳过"}
        text = (f"{tid} {info['title']}（{info['level']}）· 掌握度 {info['mastery']} / 目标 {target}"
                f"{' · 已达标' if info['met'] else ''}\n知识点：{info['note'] or '暂无'} · 题目 {len(info['questions'])} 道"
                f" · 实验 {', '.join(info['exercises']) or '无'}")
        if prereqs:
            text += "\n前置：" + "、".join(f"{p['topic']}（{label[p['state']]}）" for p in prereqs)
    emit(info, args.json, text)


def cmd_skip(args):
    need_profile()
    repo = Repo()
    unknown = [x for x in args.topics if x not in repo.topics]
    if unknown:
        raise SystemExit(tx(f"未登记的主题：{unknown}", f"Unregistered topics: {unknown}"))
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    ev = {"ts": now, "mode": "unskip" if args.undo else "skip", "topics": args.topics}
    if args.reason:
        ev["reason"] = args.reason
    with open(learner_dir() / "events.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    if args.undo:
        head = tx("已恢复学习：", "Back on the learning path: ")
    else:
        head = tx("已标记为跳过（学习路径中不再推荐，前置检查视为已满足；已有的掌握度记录不变）：",
                  "Marked as skipped (no longer recommended on the path and treated as satisfied in prerequisite "
                  "checks; existing mastery records are unchanged): ")
    print(head + join_list(args.topics))


def cmd_rebuild(args):
    need_profile()
    mastery, queue = compute_state(load_events())
    write_state(mastery, queue)
    print(tx(f"已重算：{len(mastery)} 个主题，{len(queue)} 道复习题",
             f"Rebuilt: {len(mastery)} topics, {len(queue)} review items"))


def cmd_due(args):
    need_profile()
    repo = Repo()
    _, queue = compute_state(load_events())
    day = today().isoformat()
    rows = []
    for qid, it in queue.items():
        if it["due"] > day:
            continue
        q = repo.questions.get(qid)
        topic = ((q or {}).get("meta", {}).get("topics") or ["?"])[0]
        if args.scope and not (topic == args.scope or topic.startswith(args.scope + ".")):
            continue
        rows.append({"id": qid, "title": (q or {}).get("meta", {}).get("title"),
                     "title_en": repo.title_en("question", qid) if q else None, "topic": topic,
                     "path": (q or {}).get("path"), "path_en": repo.translation_path("question", qid) if q else None,
                     "due": it["due"], "ease": it["ease"],
                     "overdue_days": (today() - date.fromisoformat(it["due"])).days})
    rows.sort(key=lambda r: (r["due"], r["ease"]))
    total = len(rows)
    rows = rows[: args.limit]
    upcoming = sorted(it["due"] for it in queue.values() if it["due"] > day)
    text = "\n".join(tx(f"{r['id']} [{r['topic']}] {r['title']}（到期 {r['due']}）",
                        f"{r['id']} [{r['topic']}] {r['title_en'] or r['title']} (due {r['due']})") for r in rows)
    if not rows:
        text = tx("没有到期题目", "Nothing due") + (tx(f"，下一次到期：{upcoming[0]}", f"; next due: {upcoming[0]}")
                                                  if upcoming else "")
    elif total > len(rows):
        text += tx(f"\n……另有 {total - len(rows)} 题到期", f"\n… and {total - len(rows)} more due")
    emit({"due": rows, "total_due": total, "next_due": upcoming[0] if upcoming else None}, args.json, text)


def cmd_progress(args):
    prof = need_profile()
    repo = Repo()
    events = load_events()
    mastery, queue = compute_state(events)
    role_id = args.role or prof.get("target_role")
    role, targets, weights = role_targets(repo, role_id, prof.get("seniority"))
    skipped = skipped_topics(events)
    rows, num, den = [], 0.0, 0.0
    for tid, tgt in targets.items():
        m = effective(mastery, tid)
        w = WEIGHTS.get(weights[tid], 2)
        num += w * min(m, tgt)
        den += w * tgt
        level = (repo.topics.get(tid) or {}).get("level", "L2")
        met = is_met(mastery, tid, tgt)
        gap_v = 0.0 if met else round(max(0.0, tgt - m), 2) or 0.5   # 分数够但验证次数不足时，仍算小差距
        est = 0.0 if (met or tid in skipped) else round(LEVEL_HOURS.get(level, 2) * min(1.0, gap_v / tgt if tgt else 1), 1)
        rows.append({"topic": tid, "title": (repo.topics.get(tid) or {}).get("title") or tid,
                     "title_en": repo.topic_title_en(tid), "domain": tid.split(".")[0], "level": level,
                     "mastery": m, "target": tgt, "gap": gap_v, "met": met, "weight": weights[tid],
                     "skipped": tid in skipped, "has_note": tid in repo.notes,
                     "has_note_en": repo.translation("note", tid) is not None, "est_hours": est,
                     "last_seen": (mastery.get(tid) or {}).get("last_seen")})
    readiness = round(100 * num / den) if den else 0
    domains: dict = {}
    for r in rows:
        d = domains.setdefault(r["domain"], {"met": 0, "total": 0, "m": 0.0, "t": 0.0})
        d["total"] += 1
        d["met"] += r["met"]
        d["m"] += r["mastery"]
        d["t"] += r["target"]
    since7 = (today() - timedelta(days=7)).isoformat()
    recent = [e for e in events if e.get("score") is not None and e.get("ts", "")[:10] >= since7]
    sessions: dict = {}
    for e in events:
        if e.get("mode") == "interview":
            sessions.setdefault(e.get("session"), []).append(e)
    trend = []
    for k, evs in sorted(sessions.items()):
        dims = [e["dims"] for e in evs if e.get("dims")]
        trend.append({"session": k, "n": len(evs), "avg": round(sum(float(e["score"]) for e in evs) / len(evs), 2),
                      "dims": {d: round(sum(x[d] for x in dims) / len(dims), 1) for d in dims[0]} if dims else None})
    trend = trend[-3:]
    top_gaps = sorted((r for r in rows if not r["skipped"]),
                      key=lambda r: -(r["gap"] * WEIGHTS.get(r["weight"], 2)))[:5]
    due = sum(1 for it in queue.values() if it["due"] <= today().isoformat())
    td = prof.get("target_date")
    days_left = (date.fromisoformat(str(td)) - today()).days if td else None
    minutes = float((prof.get("preferences") or {}).get("session_minutes") or 30)
    hours_needed = round(sum(r["est_hours"] for r in rows), 1)
    hours_available = round(max(0, days_left) * minutes / 60, 1) if days_left is not None else None
    result = {"role": role_id, "seniority": prof.get("seniority"), "readiness": readiness,
              "days_left": days_left, "session_minutes": minutes,
              "hours_needed": hours_needed, "hours_available": hours_available,
              "minutes_per_day_needed": round(hours_needed * 60 / days_left) if days_left and days_left > 0 else None,
              "recent7": {"answers": len(recent),
                          "avg": round(sum(float(e["score"]) for e in recent) / len(recent), 2) if recent else None},
              "due": due, "domains": {k: {"met": v["met"], "total": v["total"],
                                           "avg_mastery": round(v["m"] / v["total"], 2),
                                           "avg_target": round(v["t"] / v["total"], 2)} for k, v in domains.items()},
              "top_gaps": top_gaps, "interview_trend": trend, "topics": rows}
    short = hours_available is not None and hours_needed > hours_available
    if LANG == "en":
        out = [f"# Progress · target: {loc(role)} ({prof.get('seniority', 'mid')})",
               f"**Role readiness**: {readiness}%" + (f" · **Days to interview**: {result['days_left']}" if td else ""),
               f"**Last 7 days**: {count_en(len(recent), 'answer')}" +
               (f", average {result['recent7']['avg']}" if recent else "") + f" · **Due for review**: {due}",
               f"**Time estimate**: about {hours_needed} hours still needed" + (
                   f"; at {minutes:g} minutes a day you have about {hours_available} hours before the interview" +
                   (" (not enough time — cut scope or study about "
                    f"{result['minutes_per_day_needed']} minutes a day)" if short else "")
                   if hours_available is not None else ""), "",
               "| Domain | Met / required | Avg mastery | Avg target |", "|---|---|---|---|"]
        out += [f"| {loc(repo.domains.get(k)) or k} | {v['met']}/{v['total']} | {v['avg_mastery']} | {v['avg_target']} |"
                for k, v in result["domains"].items()]
        out += ["", "**Largest gaps**", "", "| Topic | Mastery → target | Weight | Note |", "|---|---|---|---|"]
        out += [f"| {r['topic']} {r['title_en'] or r['title']} | {r['mastery']} → {r['target']} | {r['weight']} | "
                f"{('yes (English)' if r['has_note_en'] else 'yes') if r['has_note'] else 'not yet'} |" for r in top_gaps]
        sk = [r["topic"] for r in rows if r["skipped"]]
        if sk:
            out += ["", f"**Skipped (self-reported as known, unverified, excluded from readiness)**: {', '.join(sk)}"]
        if trend:
            out += ["", "**Interview trend**: " + " → ".join(
                f"{x['avg']} ({count_en(x['n'], 'question')}" + (
                    f", accuracy/depth/structure/trade-offs {x['dims']['accuracy']}/{x['dims']['depth']}/"
                    f"{x['dims']['structure']}/{x['dims']['tradeoffs']}" if x["dims"] else "") + ")"
                for x in trend)]
        emit(result, args.json, "\n".join(out))
        return
    out = [f"# 学习进度 · 目标：{role.get('title')}（{prof.get('seniority', 'mid')}）",
           f"**岗位就绪度**：{readiness}%" + (f" · **距面试日**：{result['days_left']} 天" if td else ""),
           f"**近 7 天**：作答 {len(recent)} 次" +
           (f"，平均分 {result['recent7']['avg']}" if recent else "") + f" · **待复习**：{due} 题",
           f"**时间预估**：还需约 {hours_needed} 小时" + (
               f"；按每天 {minutes:g} 分钟，到面试日可用约 {hours_available} 小时" +
               ("（时间不够，需要取舍或增加每日时长，约需每天 "
                f"{result['minutes_per_day_needed']} 分钟）" if short else "")
               if hours_available is not None else ""), "",
           "| 领域 | 已达标/要求 | 平均掌握度 | 平均目标 |", "|---|---|---|---|"]
    out += [f"| {k} | {v['met']}/{v['total']} | {v['avg_mastery']} | {v['avg_target']} |"
            for k, v in result["domains"].items()]
    out += ["", "**差距最大的主题**", "", "| 主题 | 掌握度 → 目标 | 权重 | 知识库 |", "|---|---|---|---|"]
    out += [f"| {r['topic']} {r['title']} | {r['mastery']} → {r['target']} | {r['weight']} | "
            f"{'有' if r['has_note'] else '暂无'} |" for r in top_gaps]
    sk = [r["topic"] for r in rows if r["skipped"]]
    if sk:
        out += ["", f"**已跳过（自述已掌握，未经验证，不计入就绪度）**：{'、'.join(sk)}"]
    if trend:
        out += ["", "**面试趋势**：" + " → ".join(
            f"{x['avg']}（{x['n']} 题" + (f"，准确/深度/结构/权衡 {x['dims']['accuracy']}/{x['dims']['depth']}/"
                                       f"{x['dims']['structure']}/{x['dims']['tradeoffs']}" if x["dims"] else "") + "）"
            for x in trend)]
    emit(result, args.json, "\n".join(out))


# ---------------------------------------------------------------------------
# 维护者命令
# ---------------------------------------------------------------------------
def _req(repo, where, meta, fields):
    for f in fields:
        if meta.get(f) in (None, ""):
            repo.err(where, f"缺少必填字段 {f}")


def _req_en(repo, where, obj, keys, label=""):
    """中文字段存在时，对应的英文字段 <key>_en 必须存在（双语课程结构）。"""
    for k in keys:
        if obj.get(k) not in (None, "") and obj.get(f"{k}_en") in (None, ""):
            repo.err(where, f"{label}缺少 {k}_en（{k} 的英文版本）")


def _check_sections(repo, where, body, required, strict_order=True):
    titles = [x for x, _ in sections(body)]
    missing = [x for x in required if x not in titles]
    if missing:
        repo.err(where, f"缺少章节：{missing}")
        return False
    if [x for x in titles if x in required] != required:
        (repo.err if strict_order else repo.warn)(where, "章节顺序与规范不一致")
    return True


def lint_translations(repo: Repo):
    """校验 *.en.md 译文：ID 与原文对应、字段、英文章节、rubric 行数与权重、source_digest 是否过期。"""
    for (kind, cid, lang), tr in sorted(repo.translations.items()):
        m, w = tr["meta"], tr["path"]
        _req(repo, w, m, TRANSLATION_FIELDS)
        if m.get("lang") not in (None, "") and m.get("lang") != lang:
            repo.err(w, f"lang 应为 {lang}（与文件名一致），实际为 {m.get('lang')}")
        extra = [k for k in m if k not in TRANSLATION_FIELDS]
        if extra:
            repo.err(w, f"译文不应重复原文的元数据（从原文继承）：{extra}")
        if m.get("translated") not in (None, ""):
            try:
                date.fromisoformat(str(m["translated"]))
            except ValueError:
                repo.err(w, f"translated 日期格式错误：{m.get('translated')}")
        digest = str(m.get("source_digest") or "")
        if digest and not re.fullmatch(r"[0-9a-f]{12}", digest):
            repo.err(w, f"source_digest 应为 12 位小写十六进制：{digest}")
        src = repo.source_of(kind, cid)
        if not src:
            names = {"note": "知识点", "question": "题目", "exercise": "实验"}
            repo.err(w, f"译文 ID {cid} 没有对应的{names[kind]}原文")
            continue
        expect = (src["path"] + "/README.md") if kind == "exercise" else src["path"]
        if tr["source"] != expect:
            repo.err(w, f"译文应与原文放在同一目录：{expect[:-3]}.{lang}.md")
        if kind == "note":
            _check_sections(repo, w, tr["body"], NOTE_SECTIONS_EN)
        elif kind == "question":
            if _check_sections(repo, w, tr["body"], Q_SECTIONS_EN):
                src_rows = [wt for _, wt in rubric_rows(dict(sections(src["body"])).get("评分 Rubric", ""))]
                tr_rows = [wt for _, wt in rubric_rows(dict(sections(tr["body"])).get("Rubric", ""))]
                if src_rows != tr_rows:
                    repo.err(w, f"Rubric 与原文不一致：原文 {len(src_rows)} 行、权重 {[f'{x:g}' for x in src_rows]}，"
                                f"译文 {len(tr_rows)} 行、权重 {[f'{x:g}' for x in tr_rows]}")
        elif len(sections(tr["body"])) != len(sections(src["body"])):
            repo.warn(w, f"章节数（{len(sections(tr['body']))}）与原文（{len(sections(src['body']))}）不一致")
        if digest and digest != body_digest(src["body"]):
            repo.warn(w, f"译文已过期 / translation is stale：原文已修改（source_digest {digest} ≠ "
                         f"{body_digest(src['body'])}），同步译文后运行 python3 tools/lal.py i18n --stamp {w}")


def lint(repo: Repo, check_stale: bool = False):
    topics = repo.topics
    stale_notes = []
    tax_path = "curriculum/taxonomy.yaml"
    levels = repo.taxonomy.get("levels") or {}
    if levels and sorted(repo.taxonomy.get("levels_en") or {}) != sorted(levels):
        repo.err(tax_path, f"levels_en 必须与 levels 的键一致：{sorted(levels)}")
    for did, d in repo.domains.items():
        _req_en(repo, tax_path, d, ["title"], f"领域 {did} ")
    for tid, t in topics.items():
        _req_en(repo, tax_path, t, ["title"], f"{tid} ")
        if not tid.startswith(t["domain"] + "."):
            repo.err("curriculum/taxonomy.yaml", f"{tid} 不以领域 {t['domain']}. 开头")
        if t.get("level") not in LEVELS:
            repo.err("curriculum/taxonomy.yaml", f"{tid} level 非法：{t.get('level')}")
        if t.get("volatility") is not None and t.get("volatility") not in VOLATILITIES:
            repo.err("curriculum/taxonomy.yaml", f"{tid} volatility 非法：{t.get('volatility')}")
    for sid, s in repo.sources.items():
        w = f"{s.get('_file', 'sources')}#{sid}"
        _req(repo, w, s, ["id", "title", "url", "type", "lang", "license", "reuse", "trust", "status"])
        if s.get("reuse") == "adapt" and s.get("license") not in PERMISSIVE:
            repo.err(w, f"许可证 {s.get('license')} 不允许 reuse: adapt")
        if s.get("reuse") not in ("adapt", "link-only"):
            repo.err(w, f"reuse 非法：{s.get('reuse')}")
        for t in s.get("topics") or []:
            if not (t in topics or (t.endswith(".*") and t[:-2] in repo.domains)):
                repo.err(w, f"未登记的主题：{t}")
    for rid, r in repo.roles.items():
        _req_en(repo, r["_path"], r, ["title", "description"])
        mix = r.get("interview_mix") or {}
        if abs(sum(float(v) for v in mix.values()) - 1) > 1e-6:
            repo.err(r["_path"], "interview_mix 合计不为 1")
        for k in mix:
            if k not in Q_TYPES:
                repo.err(r["_path"], f"未知题型：{k}")
        for q in r.get("requirements") or []:
            if q.get("topic") not in topics:
                repo.err(r["_path"], f"未登记的主题：{q.get('topic')}")
            if not 0 <= float(q.get("target", -1)) <= 5:
                repo.err(r["_path"], f"{q.get('topic')} target 超出 0–5")
            if q.get("weight") not in WEIGHTS:
                repo.err(r["_path"], f"{q.get('topic')} weight 非法")
    for pid, p in repo.paths.items():
        _req_en(repo, p["_path"], p, ["title", "description"])
        if p.get("for_role") not in repo.roles:
            repo.err(p["_path"], f"未知岗位：{p.get('for_role')}")
        for si, st in enumerate(p.get("stages") or [], 1):
            _req_en(repo, p["_path"], st, ["name", "goal"], f"第 {si} 阶段 ")
            for t in st.get("topics") or []:
                if t not in topics:
                    repo.err(p["_path"], f"未登记的主题：{t}")
    for nid, n in repo.notes.items():
        m, w = n["meta"], n["path"]
        _req(repo, w, m, ["id", "title", "level", "interview_weight", "status", "updated"])
        for f in ("prerequisites", "sources"):
            if not isinstance(m.get(f), list):
                repo.err(w, f"{f} 必须是列表")
        if nid not in topics:
            repo.err(w, f"ID {nid} 未在 taxonomy 登记")
            continue
        expect = "knowledge/" + nid.replace(".", "/", 1) + ".md"
        if w != expect:
            repo.err(w, f"文件路径应为 {expect}")
        if m.get("level") != topics[nid].get("level"):
            repo.warn(w, f"level {m.get('level')} 与 taxonomy 中的 {topics[nid].get('level')} 不一致")
        if m.get("status") not in STATUSES:
            repo.err(w, f"status 非法：{m.get('status')}")
        if m.get("interview_weight") not in INTERVIEW_WEIGHT:
            repo.err(w, "interview_weight 非法")
        for p in m.get("prerequisites") or []:
            if p not in topics:
                repo.err(w, f"未登记的前置主题：{p}")
        for s in m.get("sources") or []:
            if (s or {}).get("id") not in repo.sources:
                repo.err(w, f"未登记的素材：{(s or {}).get('id')}")
        if m.get("exercise") and m["exercise"] not in repo.exercises:
            repo.err(w, f"exercise 中的实验不存在：{m['exercise']}")
        if not m.get("sources") and not nid.startswith("career."):
            repo.err(w, "sources 至少 1 条")
        for q in m.get("related_questions") or []:
            if q not in repo.questions:
                repo.err(w, f"related_questions 中的题目不存在：{q}")
        for e in m.get("related_exercises") or []:
            if e not in repo.exercises:
                repo.err(w, f"related_exercises 中的实验不存在：{e}")
        titles = [t for t, _ in sections(n["body"])]
        missing = [s for s in NOTE_SECTIONS if s not in titles]
        if missing:
            repo.err(w, f"缺少章节：{missing}")
        elif [t for t in titles if t in NOTE_SECTIONS] != NOTE_SECTIONS:
            repo.warn(w, "章节顺序与规范不一致")
        if check_stale and m.get("updated"):
            try:
                upd = date.fromisoformat(str(m["updated"]))
                vol = topics[nid].get("volatility") or "medium"
                max_days = VOLATILITIES.get(vol, 180)
                age = (today() - upd).days
                if age > max_days:
                    stale_notes.append({"topic": nid, "title": m.get("title"), "volatility": vol,
                                        "updated": upd.isoformat(), "age_days": age,
                                        "max_days": max_days, "path": w})
            except ValueError:
                repo.err(w, f"updated 日期格式错误：{m.get('updated')}")
    for qid, q in repo.questions.items():
        m, w = q["meta"], q["path"]
        _req(repo, w, m, ["id", "title", "type", "difficulty", "interview_weight", "status", "updated"])
        mm = re.match(r"^q\.([a-z0-9-]+)\.(\d{4})$", qid)
        if not mm:
            repo.err(w, f"ID 格式应为 q.<domain>.<nnnn>：{qid}")
        else:
            dom, num = mm.groups()
            if not re.match(rf"^questions/{dom}/{num}-[a-z0-9-]+\.md$", w):
                repo.err(w, f"文件路径应为 questions/{dom}/{num}-<slug>.md")
        ts = m.get("topics") or []
        if not ts:
            repo.err(w, "topics 不能为空")
        for t in ts:
            if t not in topics:
                repo.err(w, f"未登记的主题：{t}")
        for r in m.get("roles") or []:
            if r not in repo.roles:
                repo.err(w, f"未知岗位：{r}")
        if ts:
            # roles 为空表示通用；非空时必须包含所有要求该主主题的岗位，否则这些岗位的面试抽不到这道题
            need = sorted(rid for rid, role in repo.roles.items()
                          if any(x.get("topic") == ts[0] for x in role.get("requirements") or []))
            missing = [r for r in need if m.get("roles") and r not in m["roles"]]
            if missing:
                repo.err(w, f"roles 缺少要求主主题 {ts[0]} 的岗位：{missing}")
        if m.get("type") not in Q_TYPES:
            repo.err(w, f"type 非法：{m.get('type')}")
        if not isinstance(m.get("difficulty"), int) or not 1 <= m["difficulty"] <= 5:
            repo.err(w, "difficulty 必须是 1–5 的整数")
        if m.get("status") not in STATUSES:
            repo.err(w, f"status 非法：{m.get('status')}")
        for s in m.get("sources") or []:
            if (s or {}).get("id") not in repo.sources:
                repo.err(w, f"未登记的素材：{(s or {}).get('id')}")
        if m.get("exercise") and m["exercise"] not in repo.exercises:
            repo.err(w, f"exercise 中的实验不存在：{m['exercise']}")
        secs = dict(sections(q["body"]))
        missing = [s for s in Q_SECTIONS if s not in secs]
        if missing:
            repo.err(w, f"缺少章节：{missing}")
            continue
        total = sum(wt for _, wt in rubric_rows(secs["评分 Rubric"]))
        if abs(total - 10) > 1e-6:
            repo.err(w, f"rubric 权重合计为 {total:g}，应为 10")
        follow = [ln for ln in secs["追问链"].split("\n") if re.match(r"^\s*(\d+\.|-)\s+\S", ln)]
        if len(follow) < 2:
            repo.err(w, "追问链至少 2 条")
        if not re.search(r"^\s*-\s+\S", secs["常见错误 / 减分项"], re.M):
            repo.err(w, "常见错误 / 减分项至少 1 条")
    for eid, e in repo.exercises.items():
        m, w = e["meta"], e["path"]
        _req(repo, w, m, ["id", "title", "topics", "difficulty", "run", "status", "updated"])
        for t in m.get("topics") or []:
            if t not in topics:
                repo.err(w, f"未登记的主题：{t}")
        for sub in ("starter", "tests"):
            if not (repo.root / w / sub).is_dir():
                repo.err(w, f"缺少 {sub}/ 目录")
    lint_translations(repo)
    stale_notes.sort(key=lambda x: (-x["age_days"], x["topic"]))
    return stale_notes


def cmd_lint(args):
    repo = Repo()
    stale = lint(repo, check_stale=getattr(args, "check_stale", False))
    if getattr(args, "json", False):
        payload = {"errors": repo.errors, "warnings": repo.warnings, "stale_notes": stale,
                   "counts": {"topics": len(repo.topics), "notes": len(repo.notes),
                              "questions": len(repo.questions), "exercises": len(repo.exercises),
                              "sources": len(repo.sources), "translations": len(repo.translations)}}
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        bad = bool(repo.errors) or (getattr(args, "fail_on_stale", False) and bool(stale))
        sys.exit(1 if bad else 0)
    for e in repo.errors:
        print(tx("错误  ", "error  ") + e)
    for w in repo.warnings:
        print(tx("警告  ", "warning  ") + w)
    if getattr(args, "check_stale", False):
        if stale:
            print(f"\n保鲜期提醒（{len(stale)} 篇超过周期）：")
            for st in stale:
                print(f"  超期  {st['topic']} [{st['volatility']}] 已过 {st['age_days']} 天"
                      f"（上限 {st['max_days']} 天，updated {st['updated']}）")
        else:
            print("\n保鲜期检查：全部知识点均在保鲜期内")
    n_tr = len(repo.translations)
    print(tx(f"\n{len(repo.topics)} 个主题 · {len(repo.notes)} 个知识点 · {len(repo.questions)} 道题 · "
             f"{len(repo.exercises)} 个实验 · {len(repo.sources)} 条素材" + (f" · {n_tr} 篇译文" if n_tr else "") +
             f" —— {len(repo.errors)} 个错误，{len(repo.warnings)} 个警告",
             f"\n{len(repo.topics)} topics · {len(repo.notes)} notes · {len(repo.questions)} questions · "
             f"{len(repo.exercises)} exercises · {len(repo.sources)} sources" + (f" · {count_en(n_tr, 'translation')}" if n_tr else "") +
             f" — {count_en(len(repo.errors), 'error')}, {count_en(len(repo.warnings), 'warning')}"))
    bad = bool(repo.errors) or (getattr(args, "fail_on_stale", False) and bool(stale))
    sys.exit(1 if bad else 0)


def cmd_calibrate(args):
    """评分员校准：对比 grader 的打分与校准用例的预期区间。"""
    repo = Repo()
    cases_path = repo.root / "evals/grader/cases.jsonl"
    cases = {}
    for n, line in enumerate(cases_path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        c = json.loads(line)
        problems = [f for f in ("id", "question_id", "level", "answer", "expected") if f not in c]
        lo, hi = (c.get("expected") or [None, None])[:2]
        if problems or not (isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and 0 <= lo <= hi <= 1):
            raise SystemExit(f"cases.jsonl 第 {n} 行格式错误：缺少 {problems} 或 expected 不是 [下限, 上限]")
        if c["question_id"] not in repo.questions:
            raise SystemExit(f"cases.jsonl 第 {n} 行：未知题目 {c['question_id']}")
        if c["level"] not in ("good", "medium", "bad"):
            raise SystemExit(f"cases.jsonl 第 {n} 行：level 必须是 good / medium / bad")
        cases[c["id"]] = c
    if not args.results:
        print(f"校准用例格式正确：{len(cases)} 条，覆盖 {len({c['question_id'] for c in cases.values()})} 道题")
        return
    results = {}
    for line in Path(args.results).read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            results[r["case_id"]] = float(r["score"])
    rows, in_range, abs_err = [], 0, 0.0
    for cid, c in sorted(cases.items()):
        if cid not in results:
            continue
        s = results[cid]
        lo, hi = c["expected"]
        ok = lo <= s <= hi
        in_range += ok
        abs_err += 0 if ok else min(abs(s - lo), abs(s - hi))
        rows.append((cid, c["question_id"], c["level"], s, lo, hi, ok))
    # 同一道题内，good > medium > bad 的顺序必须成立
    order = {"good": 2, "medium": 1, "bad": 0}
    by_q: dict = {}
    for cid, qid, level, s, *_ in rows:
        if cases[cid].get("distractor"):   # 干扰用例（篇幅长但没答到点）只检查区间，不参与顺序比较
            continue
        by_q.setdefault(qid, []).append((order[level], s, cid))
    violations = []
    for qid, items in by_q.items():
        for a in items:
            for b in items:
                if a[0] > b[0] and a[1] <= b[1]:
                    violations.append(f"{qid}: {a[2]}({a[1]:.2f}) 应高于 {b[2]}({b[1]:.2f})")
    graded = len(rows)
    for cid, qid, level, s, lo, hi, ok in rows:
        if not ok:
            print(f"越界  {cid} [{level}] 得分 {s:.2f}，预期 {lo:.2f}–{hi:.2f}")
    for v in violations:
        print(f"顺序  {v}")
    missing = len(cases) - graded
    rate = in_range / graded if graded else 0
    print(f"\n已评 {graded}/{len(cases)} 条 · 落在预期区间 {in_range}（{rate:.0%}） · 区间外平均偏差 "
          f"{(abs_err / max(1, graded - in_range)):.2f} · 顺序违例 {len(violations)}" +
          (f" · 缺少 {missing} 条结果" if missing else ""))
    sys.exit(0 if rate >= args.threshold and not violations else 1)


_RAN_TESTS = re.compile(r"^Ran (\d+) tests? in ", re.M)
_LOAD_ERRORS = re.compile(r"\b(SyntaxError|IndentationError|TabError|ImportError|ModuleNotFoundError)\b")


def exercise_run_problem(output: str, returncode: int, expect_pass: bool):
    """判断一次实验测试运行是否符合预期：符合时返回 None，否则返回问题描述。

    solution 必须真的跑了测试并全部通过；starter 必须“测试真的运行了，并且失败”。只看返回码不够：
    起始代码有语法错误、缺少被导入的名字时，测试模块根本加载不了，返回码同样非 0。以下情况都不算合格的失败：
    Ran 0 tests、unittest.loader._FailedTest（测试模块导入失败）、测试开始前就因
    SyntaxError / ImportError / ModuleNotFoundError 退出（输出中没有 “Ran N tests”）。"""
    ran = [int(n) for n in _RAN_TESTS.findall(output)]
    no_tests = (ran and min(ran) == 0) or bool(re.search(r"\bno tests ran\b|collected 0 items", output))
    if expect_pass:
        if returncode != 0:
            return f"期望测试通过，实际返回码 {returncode}"
        return "没有运行任何测试（Ran 0 tests）" if no_tests else None
    if returncode == 0:
        return "期望测试失败，但起始代码直接通过了测试"
    if no_tests:
        return "没有运行任何测试（Ran 0 tests）"
    if "unittest.loader._FailedTest" in output or re.search(r"errors? during collection|ERROR collecting", output):
        return "测试模块加载失败（unittest.loader._FailedTest）：起始代码无法被测试导入，测试没有真正运行"
    m = _LOAD_ERRORS.search(output)
    if not ran and m:
        return f"测试开始前就因 {m.group(1)} 退出，测试没有真正运行"
    return None


def cmd_verify_exercises(args):
    """每个实验：solution/ + tests/ 必须真的运行并通过；starter/ + tests/ 必须真的运行并失败。"""
    import shlex
    import subprocess
    import tempfile
    repo = Repo()
    failures = 0
    if not repo.exercises:
        print("没有实验")
    for eid, e in sorted(repo.exercises.items()):
        base = repo.root / e["path"]
        cmd = shlex.split(str(e["meta"].get("run") or ""))
        for variant, expect_pass in (("solution", True), ("starter", False)):
            src = base / variant
            if not src.is_dir():
                if variant == "solution":
                    print(f"跳过  {eid}: 没有 solution/")
                continue
            with tempfile.TemporaryDirectory() as tmp:
                for p in src.iterdir():
                    (shutil.copytree if p.is_dir() else shutil.copy)(p, Path(tmp) / p.name)
                shutil.copytree(base / "tests", Path(tmp) / "tests")
                r = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=120)
            problem = exercise_run_problem(r.stdout + "\n" + r.stderr, r.returncode, expect_pass)
            ok = problem is None
            failures += not ok
            print(f"{'通过' if ok else '失败'}  {eid} [{variant}] 期望{'测试通过' if expect_pass else '测试失败'}，"
                  f"实际返回码 {r.returncode}" + (f"（{problem}）" if problem else ""))
            if not ok:
                print((r.stdout + r.stderr)[-1500:])
    sys.exit(1 if failures else 0)


def cmd_coverage(args):
    repo = Repo()
    role_ids = [args.role] if args.role else list(repo.roles)
    weight_of: dict = {}
    for rid in role_ids:
        for r in (repo.roles.get(rid) or {}).get("requirements") or []:
            weight_of[r["topic"]] = max(weight_of.get(r["topic"], 0), WEIGHTS.get(r["weight"], 2))
    path_pos: dict = {}
    for pid, p in repo.paths.items():
        for si, st in enumerate(p.get("stages") or [], 1):
            for t in st.get("topics") or []:
                path_pos[t] = min(path_pos.get(t, 99), si)
    rows = []
    for tid, t in repo.topics.items():
        note = repo.notes.get(tid)
        nq = len(repo.questions_for_topic(tid, primary_only=True))
        nx = sum(1 for e in repo.exercises.values() if tid in (e["meta"].get("topics") or []))
        need_q = 3 if weight_of.get(tid, 0) >= 3 else 2 if weight_of.get(tid) else 1
        done = (note is not None) + min(nq, need_q) / need_q
        prio = weight_of.get(tid, 0) * 10 + (5 - path_pos.get(tid, 5)) * 3 - done * 10
        rows.append({"topic": tid, "title": t.get("title"), "title_en": t.get("title_en"),
                     "note": note["meta"].get("status") if note else None,
                     "questions": nq, "need_questions": need_q, "exercises": nx,
                     "role_weight": weight_of.get(tid, 0), "path_stage": path_pos.get(tid),
                     "complete": note is not None and nq >= need_q, "priority": round(prio, 1)})
    rows.sort(key=lambda r: -r["priority"])
    todo = [r for r in rows if not r["complete"]]
    if args.todo:
        rows = todo
    rows = rows[: args.limit] if args.limit else rows
    n_note = sum(1 for t in repo.topics if t in repo.notes)
    head = tx(f"覆盖率：知识点 {n_note}/{len(repo.topics)} · 题目 {len(repo.questions)} 道 · 实验 {len(repo.exercises)} 个 · "
              f"完整主题 {len(repo.topics) - len(todo)}/{len(repo.topics)}",
              f"Coverage: notes {n_note}/{len(repo.topics)} · {len(repo.questions)} questions · "
              f"{len(repo.exercises)} exercises · complete topics {len(repo.topics) - len(todo)}/{len(repo.topics)}")
    if args.todo and not todo:
        out = [head, "", tx("全部主题已完整覆盖", "All topics are fully covered")]
    else:
        out = [head, "", tx("| 优先级 | 主题 | 知识点 | 题目 | 实验 | 岗位权重 | 路径阶段 |",
                            "| Priority | Topic | Note | Questions | Exercises | Role weight | Path stage |"),
               "|---|---|---|---|---|---|---|"]
        out += [f"| {r['priority']} | {r['topic']} {loc(r)} | {r['note'] or '—'} | {r['questions']}/{r['need_questions']} | "
                f"{r['exercises']} | {r['role_weight'] or '—'} | {r['path_stage'] or '—'} |" for r in rows]
    emit({"summary": head, "rows": rows}, args.json, "\n".join(out))


def _calibration_summary(repo: Repo) -> dict:
    cases_path = repo.root / "evals/grader/cases.jsonl"
    summary: dict = {"total_cases": 0, "questions_covered": 0, "latest_run": None,
                     "graded": 0, "in_range": 0, "in_range_rate": None, "order_violations": None}
    if not cases_path.exists():
        return summary
    cases = {}
    for line in cases_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            c = json.loads(line)
            cases[c["id"]] = c
    summary["total_cases"] = len(cases)
    summary["questions_covered"] = len({c["question_id"] for c in cases.values()})
    res_dir = repo.root / "evals/grader/results"
    if not res_dir.is_dir():
        return summary
    files = sorted(res_dir.glob("*.jsonl"))
    if not files:
        return summary
    latest = files[-1]
    results = {}
    for line in latest.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            results[r["case_id"]] = float(r["score"])
    order = {"good": 2, "medium": 1, "bad": 0}
    by_q: dict = {}
    graded, in_range = 0, 0
    for cid, c in cases.items():
        if cid not in results:
            continue
        s = results[cid]
        lo, hi = c["expected"][:2]
        graded += 1
        in_range += int(lo <= s <= hi)
        if not c.get("distractor"):
            by_q.setdefault(c["question_id"], []).append((order[c["level"]], s))
    violations = 0
    for items in by_q.values():
        for a in items:
            for b in items:
                if a[0] > b[0] and a[1] <= b[1]:
                    violations += 1
    summary.update({
        "latest_run": latest.name,
        "graded": graded,
        "in_range": in_range,
        "in_range_rate": round(in_range / graded, 4) if graded else None,
        "order_violations": violations,
    })
    return summary


def _question_fields(secs: dict, names: list) -> dict:
    """题目正文的结构化字段；names 为 Q_SECTIONS 或 Q_SECTIONS_EN。"""
    prompt, intent, reference, rubric, followups, mistakes = names
    return {"prompt": secs.get(prompt, ""), "intent": secs.get(intent, ""), "reference": secs.get(reference, ""),
            "rubric": [{"point": pt, "weight": wt} for pt, wt in rubric_rows(secs.get(rubric, ""))],
            "followups": secs.get(followups, ""), "mistakes": secs.get(mistakes, "")}


def _export_translations(repo: Repo, kind: str, cid: str) -> dict:
    """export-site 中每条内容的 translations 字段：{lang: {path, title, stale, translated, ...正文}}。"""
    out = {}
    for lang in sorted(TRANSLATION_LANGS):
        tr = repo.translation(kind, cid, lang)
        if not tr:
            continue
        entry = {"path": tr["path"], "title": tr["meta"].get("title"), "stale": repo.is_stale(tr, kind, cid),
                 "translated": str(tr["meta"].get("translated") or "")}
        if kind == "question":
            entry.update(_question_fields(dict(sections(tr["body"])), Q_SECTIONS_EN))
        else:
            entry["body"] = tr["body"]
            entry["sections"] = [{"title": x, "content": c} for x, c in sections(tr["body"])]
        out[lang] = entry
    return out


def cmd_export_site(args):
    """导出静态文档与课程预览站所需的 JSON 数据契约。"""
    repo = Repo()
    q_types: dict = {}
    deep_probe = 0
    high_weight_q = 0
    questions_out = []
    for qid, q in sorted(repo.questions.items()):
        m = q["meta"]
        qt = m.get("type") or "concept"
        q_types[qt] = q_types.get(qt, 0) + 1
        if m.get("interview_weight") == "high":
            high_weight_q += 1
        secs = dict(sections(q["body"]))
        fu = secs.get("追问链", "")
        if "深水区踩分点" in fu:
            deep_probe += 1
        questions_out.append({
            "id": qid, "title": m.get("title"), "title_en": repo.title_en("question", qid),
            "domain": qid.split(".")[1] if "." in qid else "",
            "topics": m.get("topics") or [], "type": qt, "difficulty": m.get("difficulty"),
            "roles": m.get("roles") or [], "exercise": m.get("exercise"),
            "interview_weight": m.get("interview_weight"), "time_min": m.get("time_min"),
            "sources": m.get("sources") or [], "status": m.get("status"),
            "updated": str(m.get("updated") or ""), "path": q["path"],
            "prompt": secs.get("题目", ""), "intent": secs.get("考察意图", ""),
            "reference": secs.get("参考答案要点", ""),
            "rubric": [{"point": pt, "weight": wt} for pt, wt in rubric_rows(secs.get("评分 Rubric", ""))],
            "followups": fu, "mistakes": secs.get("常见错误 / 减分项", ""),
            "translations": _export_translations(repo, "question", qid),
        })

    exercises_out = []
    ex_tracks = {"build": 0, "debugging": 0}
    for eid, e in sorted(repo.exercises.items()):
        m = e["meta"]
        track = "debugging" if "debug-" in eid else "build"
        ex_tracks[track] += 1
        exercises_out.append({
            "id": eid, "title": m.get("title"), "title_en": repo.title_en("exercise", eid),
            "domain": eid.split(".")[1] if "." in eid else "",
            "track": track, "topics": m.get("topics") or [], "difficulty": m.get("difficulty"),
            "time_min": m.get("time_min"), "language": m.get("language"), "run": m.get("run"),
            "status": m.get("status"), "updated": str(m.get("updated") or ""),
            "path": e["path"], "body": e["body"],
            "sections": [{"title": t, "content": c} for t, c in sections(e["body"])],
            "translations": _export_translations(repo, "exercise", eid),
        })

    notes_out = []
    for nid, n in sorted(repo.notes.items()):
        m = n["meta"]
        tinfo = repo.topics.get(nid) or {}
        notes_out.append({
            "id": nid, "title": m.get("title"), "title_en": repo.title_en("note", nid) or tinfo.get("title_en"),
            "domain": tinfo.get("domain") or nid.split(".")[0],
            "level": m.get("level"), "volatility": tinfo.get("volatility", "medium"),
            "prerequisites": m.get("prerequisites") or [], "tags": m.get("tags") or [],
            "interview_weight": m.get("interview_weight"), "sources": m.get("sources") or [],
            "related_questions": m.get("related_questions") or [],
            "related_exercises": m.get("related_exercises") or [],
            "status": m.get("status"), "updated": str(m.get("updated") or ""),
            "path": n["path"], "body": n["body"],
            "sections": [{"title": t, "content": c} for t, c in sections(n["body"])],
            "translations": _export_translations(repo, "note", nid),
        })

    taxonomy_out = []
    for did, d in repo.domains.items():
        t_list = []
        for t in d.get("topics") or []:
            tid = t["id"]
            note = repo.notes.get(tid)
            meta = (note or {}).get("meta") or {}
            t_list.append({
                "id": tid, "title": t.get("title"), "title_en": t.get("title_en"), "level": t.get("level"),
                "volatility": t.get("volatility", "medium"),
                "prerequisites": meta.get("prerequisites") or [],
                "interview_weight": meta.get("interview_weight"),
                "has_note": note is not None,
                "question_count": len(repo.questions_for_topic(tid, primary_only=True)),
                "exercise_ids": sorted(eid for eid, ex in repo.exercises.items()
                                       if tid in (ex["meta"].get("topics") or [])),
            })
        taxonomy_out.append({"id": did, "title": d.get("title"), "title_en": d.get("title_en"), "topics": t_list})

    roles_out = [{k: v for k, v in r.items() if not k.startswith("_")} for _, r in sorted(repo.roles.items())]
    paths_out = [{k: v for k, v in p.items() if not k.startswith("_")} for _, p in sorted(repo.paths.items())]
    sources_out = [{k: v for k, v in s.items() if not k.startswith("_")} for _, s in sorted(repo.sources.items())]

    payload = {
        "schema_version": 2,
        "generated_at": today().isoformat(),
        "stats": {
            "topics": len(repo.topics), "notes": len(repo.notes), "questions": len(repo.questions),
            "exercises": len(repo.exercises), "sources": len(repo.sources),
            "question_types": q_types, "exercise_tracks": ex_tracks,
            "high_weight_questions": high_weight_q, "deep_probe_questions": deep_probe,
            "translations": {lang: {plural: sum(1 for (k, _, lg) in repo.translations if k == kind and lg == lang)
                                    for kind, plural in TRANSLATION_KINDS.items()}
                             for lang in sorted(TRANSLATION_LANGS)},
        },
        "levels": repo.taxonomy.get("levels") or {}, "levels_en": repo.taxonomy.get("levels_en") or {},
        "taxonomy": taxonomy_out, "roles": roles_out, "paths": paths_out,
        "notes": notes_out, "questions": questions_out, "exercises": exercises_out,
        "sources": sources_out, "calibration_summary": _calibration_summary(repo),
    }
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = repo.root / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"已导出静态数据契约至 {out_path}（{len(notes_out)} 篇笔记 · {len(questions_out)} 道题 · "
          f"{len(exercises_out)} 个实验 · {len(sources_out)} 条素材）")


def i18n_report(repo: Repo, lang: str = "en") -> dict:
    """译文覆盖率：每类内容（不含 deprecated）的总数、已翻译数、过期数，以及缺失和过期清单。"""
    summary, missing, stale = {}, [], []
    for kind, plural in TRANSLATION_KINDS.items():
        items = {"note": repo.notes, "question": repo.questions, "exercise": repo.exercises}[kind]
        total = translated = n_stale = 0
        for cid, src in sorted(items.items()):
            if src["meta"].get("status") == "deprecated":
                continue
            total += 1
            src_file = src["path"] + "/README.md" if kind == "exercise" else src["path"]
            tr = repo.translation(kind, cid, lang)
            if not tr:
                missing.append({"kind": kind, "id": cid, "source": src_file,
                                "target": f"{src_file[:-3]}.{lang}.md"})
                continue
            translated += 1
            if repo.is_stale(tr, kind, cid):
                n_stale += 1
                stale.append({"kind": kind, "id": cid, "path": tr["path"], "source": src_file,
                              "source_digest": str(tr["meta"].get("source_digest") or ""),
                              "current_digest": body_digest(src["body"])})
        summary[plural] = {"total": total, "translated": translated, "stale": n_stale}
    return {"lang": lang, "summary": summary, "missing": missing, "stale": stale}


def stamp_translation(root: Path, path_str: str) -> dict:
    """重新计算译文的 source_digest，并把 translated 设为今天：只改 frontmatter 中这两行，其余内容原样保留。"""
    p = Path(path_str)
    if not p.is_absolute():
        p = root / p if (root / p).exists() or not p.exists() else p.resolve()
    lang = translation_lang(p)
    if not lang:
        raise SystemExit(tx(f"不是译文文件：{path_str}（文件名应为 <name>.<lang>.md，lang ∈ {sorted(TRANSLATION_LANGS)}）",
                            f"Not a translation file: {path_str} (expected <name>.<lang>.md with lang in "
                            f"{sorted(TRANSLATION_LANGS)})"))
    if not p.exists():
        raise SystemExit(tx(f"文件不存在：{path_str}", f"File not found: {path_str}"))
    src = translation_source(p)
    if not src.exists():
        raise SystemExit(tx(f"找不到中文原文：{src}", f"Source file not found: {src}"))
    _, body = load_frontmatter(src)
    digest = body_digest(body)
    text = p.read_text(encoding="utf-8")
    end = text.find("\n---", 4)
    if not text.startswith("---\n") or end < 0:
        raise SystemExit(tx(f"{path_str} 缺少 frontmatter", f"{path_str} has no frontmatter"))
    lines = text[4:end].split("\n")
    day = today().isoformat()
    values = {"source_digest": digest, "translated": day}
    old, seen = None, set()
    for i, line in enumerate(lines):
        m = re.match(r"^(source_digest|translated)\s*:(.*)$", line)
        if not m:
            continue
        key = m.group(1)
        if key == "source_digest":
            old = (_strip_comment(m.group(2)).strip().strip("'\"") or None)
        rest = line[len(_strip_comment(line)):]
        lines[i] = f"{key}: {values[key]}" + (rest if "#" in rest else "")
        seen.add(key)
    lines += [f"{k}: {v}" for k, v in values.items() if k not in seen]
    p.write_text("---\n" + "\n".join(lines) + text[end:], encoding="utf-8")
    try:
        rel = str(p.resolve().relative_to(root.resolve()))
    except ValueError:
        rel = str(p)
    return {"path": rel, "old_digest": old, "source_digest": digest, "translated": day}


def cmd_i18n(args):
    """译文覆盖率；--missing / --stale 列出缺失与过期的译文；--stamp 更新译文的 source_digest。"""
    repo = Repo()
    if args.stamp:
        done = [stamp_translation(repo.root, x) for x in args.stamp]
        emit(done, args.json, "\n".join(
            tx(f"已更新 {d['path']}：source_digest {d['old_digest'] or '—'} → {d['source_digest']}，translated {d['translated']}",
               f"Stamped {d['path']}: source_digest {d['old_digest'] or '—'} → {d['source_digest']}, "
               f"translated {d['translated']}") for d in done))
        return
    rep = i18n_report(repo, args.target)
    names = {"notes": tx("知识点", "notes"), "questions": tx("题目", "questions"), "exercises": tx("实验", "exercises")}
    lines = [tx(f"译文覆盖率（{rep['lang']}）", f"Translation coverage ({rep['lang']})")]
    for plural, v in rep["summary"].items():
        lines.append(tx(f"  {names[plural]}：{v['translated']}/{v['total']}（过期 {v['stale']}）",
                        f"  {names[plural]:<10}{v['translated']}/{v['total']} (stale {v['stale']})"))
    kind_label = {"note": "note", "question": "question", "exercise": "exercise"}
    if args.missing:
        lines += ["", tx(f"缺少译文（{len(rep['missing'])}）：", f"Missing translations ({len(rep['missing'])}):")]
        lines += [f"  [{kind_label[x['kind']]}] {x['id']}  {x['source']} → {x['target']}" for x in rep["missing"]]
    if args.stale:
        lines += ["", tx(f"过期译文（{len(rep['stale'])}）：", f"Stale translations ({len(rep['stale'])}):")]
        lines += [f"  [{kind_label[x['kind']]}] {x['id']}  {x['path']}  "
                  f"(source_digest {x['source_digest'] or '—'} → {x['current_digest']})" for x in rep["stale"]]
    if not (args.missing or args.stale):
        lines += ["", tx("用 --missing / --stale 列出缺失或过期的译文；同步译文后运行 --stamp <译文路径> 更新 source_digest。",
                         "Use --missing / --stale to list missing or stale translations; after updating a translation, "
                         "run --stamp <path> to refresh its source_digest.")]
    emit(rep, args.json, "\n".join(lines))


def _git_remote_head(url: str, timeout: int = 8):
    import subprocess
    try:
        r = subprocess.run(["git", "ls-remote", url, "HEAD"], capture_output=True, text=True, timeout=timeout)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().split()[0]
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _update_source_yaml(path: Path, updates: dict) -> int:
    """按块安全更新 sources/*.yaml 中的字段，保留原有注释与排版。"""
    lines = path.read_text(encoding="utf-8").splitlines()
    out, changed, i = [], 0, 0
    id_re = re.compile(r"^(\s*)-\s+id:\s+(\S+)\s*$")
    while i < len(lines):
        m = id_re.match(lines[i])
        if not m or m.group(2) not in updates:
            out.append(lines[i])
            i += 1
            continue
        indent = m.group(1) + "  "
        sid = m.group(2)
        upd = updates[sid]
        block = [lines[i]]
        i += 1
        while i < len(lines):
            ln = lines[i]
            if id_re.match(ln) or (ln.strip() and not ln.startswith(indent) and not ln.lstrip().startswith("#")):
                break
            block.append(ln)
            i += 1
        # 分离块尾的空行和注释，保证新增字段插在当前条目内部
        tail = []
        while block and (not block[-1].strip() or block[-1].lstrip().startswith("#")):
            tail.insert(0, block.pop())
        new_block = []
        seen = set()
        for ln in block:
            replaced = False
            for k, v in upd.items():
                if re.match(rf"^{re.escape(indent)}{re.escape(k)}:\s*", ln):
                    new_block.append(f"{indent}{k}: {v}")
                    seen.add(k)
                    replaced = True
                    break
            if not replaced:
                new_block.append(ln)
        for k, v in upd.items():
            if k not in seen:
                new_block.append(f"{indent}{k}: {v}")
        if new_block != block:
            changed += 1
        out.extend(new_block)
        out.extend(tail)
    if changed:
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return changed


def cmd_sync_sources(args):
    """激活已引用外部素材状态（ingested / pinned_ref）并巡检上游变更。"""
    repo = Repo()
    referenced: set = set()
    for n in repo.notes.values():
        for s in n["meta"].get("sources") or []:
            if (s or {}).get("id"):
                referenced.add(s["id"])
    for q in repo.questions.values():
        for s in q["meta"].get("sources") or []:
            if (s or {}).get("id"):
                referenced.add(s["id"])

    if args.init:
        by_file: dict = {}
        day_str = today().isoformat()
        pinned_fetched = 0
        for sid in sorted(referenced):
            s = repo.sources.get(sid)
            if not s:
                continue
            upd = {}
            if s.get("status") == "candidate":
                upd["status"] = "ingested"
                if not s.get("ingested_at"):
                    upd["ingested_at"] = day_str
            if args.fetch_refs and s.get("type") == "github-repo" and not s.get("pinned_ref"):
                sha = _git_remote_head(str(s.get("url") or ""))
                if sha:
                    upd["pinned_ref"] = sha
                    pinned_fetched += 1
            if upd:
                by_file.setdefault(s["_file"], {})[sid] = upd
        updated_total = 0
        for rel, ups in sorted(by_file.items()):
            updated_total += _update_source_yaml(repo.root / rel, ups)
        res = {"referenced": len(referenced), "updated": updated_total, "pinned_fetched": pinned_fetched}
        emit(res, args.json,
             f"已同步外部信源：共扫描到 {len(referenced)} 条被引用素材，更新 {updated_total} 条为 ingested"
             + (f"，拉取 {pinned_fetched} 个 GitHub pinned_ref" if args.fetch_refs else ""))
        return

    # 巡检模式（--check 或默认）
    ingested = [sid for sid, s in repo.sources.items() if s.get("status") == "ingested"]
    still_cand = sorted(sid for sid in referenced if (repo.sources.get(sid) or {}).get("status") == "candidate")
    gh_missing_pin = sorted(
        sid for sid, s in repo.sources.items()
        if s.get("status") == "ingested" and s.get("type") == "github-repo" and not s.get("pinned_ref")
    )
    drifted, dead = [], []
    if args.check_remote:
        import urllib.error
        import urllib.request
        for sid, s in sorted(repo.sources.items()):
            if s.get("status") != "ingested":
                continue
            url = str(s.get("url") or "")
            if s.get("type") == "github-repo" and s.get("pinned_ref"):
                head = _git_remote_head(url)
                if head and head != s["pinned_ref"]:
                    drifted.append({"id": sid, "url": url, "pinned_ref": s["pinned_ref"], "remote_head": head})
            elif url.startswith("http"):
                req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "learn-agent-with-ai-health/2.0"})
                try:
                    with urllib.request.urlopen(req, timeout=8) as resp:
                        if resp.status in (404, 410):
                            dead.append({"id": sid, "url": url, "reason": f"HTTP {resp.status}"})
                except urllib.error.HTTPError as e:
                    if e.code in (404, 410):
                        dead.append({"id": sid, "url": url, "reason": f"HTTP {e.code}"})
                except OSError:
                    pass
    report = {
        "total_sources": len(repo.sources), "referenced_count": len(referenced),
        "ingested_count": len(ingested),
        "candidate_count": sum(1 for s in repo.sources.values() if s.get("status") == "candidate"),
        "referenced_still_candidate": still_cand,
        "github_ingested_missing_pin": gh_missing_pin,
        "drifted_repos": drifted, "dead_urls": dead,
    }
    lines = [
        f"外部素材总计 {report['total_sources']} 条 · 已引用 {report['referenced_count']} 条 · "
        f"ingested {report['ingested_count']} 条 · candidate {report['candidate_count']} 条",
        f"已引用但仍为 candidate：{len(still_cand)} 条" + (f"（前 5 条：{', '.join(still_cand[:5])}）" if still_cand else ""),
        f"已收录 GitHub 仓库缺少 pinned_ref：{len(gh_missing_pin)} 条",
    ]
    if args.check_remote:
        lines.append(f"上游 HEAD 变更：{len(drifted)} 条 · 死链（404/410）：{len(dead)} 条")
    emit(report, args.json, "\n".join(lines))


# ---------------------------------------------------------------------------
def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except AttributeError:
            pass
    ap = argparse.ArgumentParser(prog="lal", description="learn-agent-with-ai 命令行工具",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    lang_help = "输出语言 zh | en（默认：LAL_LANG > learner/profile.yaml 的 language > zh）"
    ap.add_argument("--lang", choices=LANGS, default=None, help=lang_help)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def add(name, fn, help_):
        p = sub.add_parser(name, help=help_)
        p.set_defaults(fn=fn)
        # 子命令也接受 --lang（放在命令前后均可）；SUPPRESS 保证未指定时不覆盖主命令上的值
        p.add_argument("--lang", choices=LANGS, default=argparse.SUPPRESS, help=lang_help)
        return p

    add("init", cmd_init, "建立 learner/ 目录（不覆盖已有文件）")
    add("status", cmd_status, "一段话的学习状态摘要")
    p = add("find", cmd_find, "查找主题和题目")
    p.add_argument("query")
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--json", action="store_true")
    p = add("next", cmd_next, "学习路径中的下一个主题或检查点")
    p.add_argument("--path")
    p.add_argument("--json", action="store_true")
    p = add("pick", cmd_pick, "面试选题")
    p.add_argument("--role")
    p.add_argument("--focus", help="领域或主题前缀，逗号分隔，如 agent,rag.rerank")
    p.add_argument("--type", default="mixed", choices=["mixed", "concept", "design", "project", "coding"])
    p.add_argument("-n", type=int, default=5, help="题数")
    p.add_argument("--max-time", type=int, help="只选建议时长不超过 N 分钟的题（学习检验、入学测评用）")
    p.add_argument("--max-difficulty", type=int, help="只选难度不超过 N 的题")
    p.add_argument("--json", action="store_true")
    p = add("record", cmd_record, "记录一次作答")
    p.add_argument("--mode", required=True, help="learn | interview | review | checkpoint | placement")
    p.add_argument("--question", help="题目 ID；临时题写 adhoc")
    p.add_argument("--score", type=float, required=True, help="0–1")
    p.add_argument("--topics", help="逗号分隔；题库题目可省略")
    p.add_argument("--difficulty", type=int)
    p.add_argument("--session")
    p.add_argument("--dims", help="准确性,深度,结构,权衡（各 1–5），如 4,3,4,2")
    p.add_argument("--hinted", action="store_true", help="有提示，得分上限 0.7")
    p.add_argument("--stage", help="检查点所属阶段，如 path.agent-engineer-30d#1")
    p.add_argument("--title", help="临时题的题目原文（临时题必填，写入事件和错题本）")
    p.add_argument("--type", choices=Q_TYPES, help="临时题的题型")
    p.add_argument("--missed", help="遗漏要点，用 | 分隔")
    p.add_argument("--misconceptions", help="误区，用 | 分隔")
    p = add("topic", cmd_topic, "单个主题的概况：前置主题掌握情况、题目、实验")
    p.add_argument("topic")
    p.add_argument("--json", action="store_true")
    p = add("skip", cmd_skip, "标记主题为已掌握、暂不学习（--undo 取消）")
    p.add_argument("topics", nargs="+")
    p.add_argument("--undo", action="store_true")
    p.add_argument("--reason")
    add("rebuild", cmd_rebuild, "从 events.jsonl 重算派生状态")
    p = add("due", cmd_due, "到期复习题")
    p.add_argument("--scope", help="领域或主题前缀")
    p.add_argument("--limit", type=int, default=15)
    p.add_argument("--json", action="store_true")
    p = add("progress", cmd_progress, "岗位进度报告")
    p.add_argument("--role")
    p.add_argument("--json", action="store_true")
    p = add("lint", cmd_lint, "校验全部内容")
    p.add_argument("--check-stale", action="store_true", help="按 taxonomy volatility 检查超期知识点")
    p.add_argument("--fail-on-stale", action="store_true", help="存在超期知识点时以非零退出")
    p.add_argument("--json", action="store_true")
    add("verify-exercises", cmd_verify_exercises, "验证实验：参考答案通过测试、起始代码不通过")
    p = add("calibrate", cmd_calibrate, "评分员校准：检查用例格式，或对比 grader 结果与预期区间")
    p.add_argument("--results", help="grader 结果 JSONL：每行 {case_id, score}")
    p.add_argument("--threshold", type=float, default=0.8, help="落在预期区间的最低比例")
    p = add("coverage", cmd_coverage, "内容覆盖率与建设优先级")
    p.add_argument("--role")
    p.add_argument("--todo", action="store_true", help="只列未完成的主题")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--json", action="store_true")
    p = add("export-site", cmd_export_site, "导出静态文档站所需的 JSON 数据契约（catalog.json）")
    p.add_argument("--out", default="site/public/data/catalog.json", help="输出路径")
    p = add("sync-sources", cmd_sync_sources, "激活并巡检外部信源状态（ingested / pinned_ref / 上游变更）")
    p.add_argument("--init", action="store_true", help="将已被引用的 candidate 素材批量激活为 ingested")
    p.add_argument("--fetch-refs", action="store_true", help="与 --init 联用，通过 git ls-remote 拉取 GitHub HEAD SHA")
    p.add_argument("--check", action="store_true", help="巡检素材状态（默认）")
    p.add_argument("--check-remote", action="store_true", help="联检上游 GitHub HEAD 变更与死链")
    p.add_argument("--json", action="store_true")
    p = add("i18n", cmd_i18n, "译文覆盖率、缺失与过期译文；--stamp 更新译文的 source_digest")
    p.add_argument("--target", default="en", choices=sorted(TRANSLATION_LANGS), help="译文语言")
    p.add_argument("--missing", action="store_true", help="列出缺少译文的内容")
    p.add_argument("--stale", action="store_true", help="列出原文已修改、需要同步的译文")
    p.add_argument("--stamp", nargs="+", metavar="PATH", help="重新计算这些译文的 source_digest，translated 设为今天")
    p.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    try:
        profile_lang = (load_profile() or {}).get("language")
    except (YAMLError, OSError, AttributeError):
        profile_lang = None
    set_lang(*pick_lang(args.lang, os.environ.get("LAL_LANG"), profile_lang))
    args.fn(args)


if __name__ == "__main__":
    main()
