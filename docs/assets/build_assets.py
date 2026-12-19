#!/usr/bin/env python3
"""生成 README 使用的 SVG 素材（横幅 + 学习闭环图），中英文 × 亮暗主题共 8 个文件。

只依赖 Python 标准库。修改文案或配色后运行：

    python3 docs/assets/build_assets.py

GitHub README 通过 <picture> + prefers-color-scheme 选择亮/暗版本。
"""
from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

OUT = Path(__file__).resolve().parent

SANS = ("-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Noto Sans', Helvetica, Arial, "
        "'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', 'Noto Sans CJK SC', sans-serif")
MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, 'Liberation Mono', monospace"

# 与 GitHub Primer 的亮/暗配色对齐，让素材和页面融为一体；只用一个强调色。
THEMES = {
    "light": {
        "bg": "#ffffff", "panel": "#f6f8fa", "border": "#d0d7de", "text": "#1f2328",
        "muted": "#59636e", "faint": "#818b98", "accent": "#6e56cf", "accent_soft": "#6e56cf",
        "ok": "#1a7f37", "dot": "#1f2328", "dot_op": "0.09", "glow_op": "0.10",
    },
    "dark": {
        "bg": "#0d1117", "panel": "#161b22", "border": "#30363d", "text": "#e6edf3",
        "muted": "#9198a1", "faint": "#6e7681", "accent": "#a594f9", "accent_soft": "#8b7cf6",
        "ok": "#3fb950", "dot": "#e6edf3", "dot_op": "0.10", "glow_op": "0.16",
    },
}

COPY = {
    "zh": {
        "eyebrow": "HARNESS-NATIVE  ·  ZERO DEPENDENCIES  ·  PYTHON 3.9+",
        "tagline": "和 AI 一起学 AI",
        "sub": "在 Claude Code、Codex、Cursor 里直接运行的",
        "sub2": "AI 工程学习与模拟面试仓库",
        "steps": [
            ("诊断", "对照目标岗位找差距", "可选入学测评"),
            ("学习", "按工程手册分块讲解", "讲完即问即测"),
            ("动手", "从零实现核心机制", "排查线上故障沙盒"),
            ("面试", "概念 · 设计 · 编码", "隔离的 grader 盲评"),
            ("复习", "SM-2 间隔重复", "错题自动回流"),
        ],
        "loopback": "薄弱点与到期题回流",
        "layer_title": ("内容", "引擎"),
        "content": [
            ("curriculum/", "岗位能力模型与 30 天路径"),
            ("knowledge/", "工程手册"),
            ("questions/", "带 rubric 与追问的题库"),
            ("exercises/", "可自动验收的实验"),
        ],
        "engine": [
            ("tools/lal.py", "零依赖、确定性的状态引擎"),
            ("events.jsonl", "事件溯源 → 掌握度"),
            ("pick / due", "防泄题选题 · 复习排期"),
            ("learner/", "本地私有，不入库"),
        ],
        "bridge": "AGENTS.md + playbooks/ 定义每一步，任何 Coding Agent 都能执行",
    },
    "en": {
        "eyebrow": "HARNESS-NATIVE  ·  ZERO DEPENDENCIES  ·  PYTHON 3.9+",
        "tagline": "Learn AI engineering, with AI.",
        "sub": "A learning and mock-interview repo that runs",
        "sub2": "inside Claude Code, Codex and Cursor",
        "steps": [
            ("Diagnose", "Gap vs. target role", "Placement quiz"),
            ("Learn", "Handbook lessons", "Inline check-ins"),
            ("Build", "Build from scratch", "Debug broken systems"),
            ("Interview", "Concept, design, code", "Isolated blind grading"),
            ("Recall", "SM-2 spacing", "Mistakes resurface"),
        ],
        "loopback": "weak spots and due items flow back",
        "layer_title": ("Content", "Engine"),
        "content": [
            ("curriculum/", "role models and 30-day paths"),
            ("knowledge/", "engineering handbooks"),
            ("questions/", "rubrics and follow-up chains"),
            ("exercises/", "auto-graded labs"),
        ],
        "engine": [
            ("tools/lal.py", "deterministic, zero-dependency"),
            ("events.jsonl", "event-sourced mastery"),
            ("pick / due", "leak-free picks, review schedule"),
            ("learner/", "local and private, never committed"),
        ],
        "bridge": "AGENTS.md + playbooks/ define every step, so any coding agent can run it",
    },
}

TERMINAL = [
    [("accent", "❯ "), ("text", "/interview type=coding")],
    [("muted", "  pick   "), ("text", "q.infra.0016"), ("faint", "  coding · D3")],
    [("muted", "  lab    "), ("text", "ex.infra.debug-cache-thrashing")],
    [("muted", "  tests  "), ("ok", "✓ 16/16 passed")],
    [("muted", "  cache  "), ("text", "0.0% → 87.0%"), ("faint", " hit rate")],
    [("muted", "  grade  "), ("text", "0.85"), ("faint", " · next review in 6d")],
    [("accent", "❯ "), ("cursor", "")],
]


def style(c: dict) -> str:
    return f"""<style>
    .sans {{ font-family: {SANS}; }}
    .mono {{ font-family: {MONO}; }}
    .text {{ fill: {c['text']}; }}
    .muted {{ fill: {c['muted']}; }}
    .faint {{ fill: {c['faint']}; }}
    .accent {{ fill: {c['accent']}; }}
    .ok {{ fill: {c['ok']}; }}
  </style>"""


def text_width(s: str, size: float) -> float:
    """粗略估算文字宽度：CJK 字符约 1em，其余约 0.52em。用于给标签留底色。"""
    return sum(size if "\u2e80" <= ch <= "\u9fff" or "\uff00" <= ch <= "\uffef" else size * 0.52 for ch in s)


def t(x, y, s, cls, size, weight=400, anchor="start", extra=""):
    return (f'<text x="{x}" y="{y}" class="{cls}" font-size="{size}" font-weight="{weight}" '
            f'text-anchor="{anchor}"{extra}>{escape(s)}</text>')


def banner(lang: str, theme: str) -> str:
    c, k = THEMES[theme], COPY[lang]
    W, H = 1280, 360
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'role="img" aria-label="learn-agent-with-ai — {escape(k["tagline"])}">',
        style(c),
        "<defs>",
        '<pattern id="dots" width="22" height="22" patternUnits="userSpaceOnUse">'
        f'<circle cx="2" cy="2" r="1.1" fill="{c["dot"]}" fill-opacity="{c["dot_op"]}"/></pattern>',
        '<linearGradient id="fade" x1="0" x2="1" y1="0" y2="0">'
        '<stop offset="0" stop-color="#fff" stop-opacity="0"/>'
        '<stop offset="0.55" stop-color="#fff" stop-opacity="1"/></linearGradient>',
        '<mask id="fadeMask"><rect x="0" y="0" width="1280" height="360" fill="url(#fade)"/></mask>',
        '<radialGradient id="glow" cx="0.5" cy="0.5" r="0.5">'
        f'<stop offset="0" stop-color="{c["accent_soft"]}" stop-opacity="{c["glow_op"]}"/>'
        f'<stop offset="1" stop-color="{c["accent_soft"]}" stop-opacity="0"/></radialGradient>',
        '<clipPath id="card"><rect x="0.5" y="0.5" width="1279" height="359" rx="16"/></clipPath>',
        "</defs>",
        f'<rect x="0.5" y="0.5" width="1279" height="359" rx="16" fill="{c["bg"]}" stroke="{c["border"]}"/>',
        '<g clip-path="url(#card)">',
        '<rect x="560" y="0" width="720" height="360" fill="url(#dots)" mask="url(#fadeMask)"/>',
        '<ellipse cx="990" cy="190" rx="360" ry="200" fill="url(#glow)"/>',
        "</g>",
    ]
    # 左侧文字
    x = 64
    parts += [
        t(x, 72, k["eyebrow"], "mono faint", 13, 500, extra=' letter-spacing="1.6"'),
        t(x, 136, "learn-agent-with-ai", "sans text", 52, 700, extra=' letter-spacing="-1.2"'),
        t(x, 186, k["tagline"], "sans accent", 27, 600),
        t(x, 228, k["sub"], "sans muted", 18),
        t(x, 255, k["sub2"], "sans muted", 18),
    ]
    # 命令胶囊
    cx = x
    for cmd in ("/learn", "/interview", "/recall", "/progress"):
        w = int(len(cmd) * 9.0 + 28)
        parts.append(f'<rect x="{cx}" y="276" width="{w}" height="32" rx="16" fill="{c["panel"]}" '
                     f'stroke="{c["border"]}"/>')
        parts.append(t(cx + w / 2, 297, cmd, "mono text", 14.5, 500, anchor="middle"))
        cx += w + 10
    # 右侧终端
    tx, ty, tw, th = 776, 52, 440, 256
    parts += [
        f'<rect x="{tx}" y="{ty}" width="{tw}" height="{th}" rx="12" fill="{c["panel"]}" stroke="{c["border"]}"/>',
        f'<line x1="{tx}" y1="{ty + 34}" x2="{tx + tw}" y2="{ty + 34}" stroke="{c["border"]}"/>',
    ]
    for i in range(3):
        parts.append(f'<circle cx="{tx + 20 + i * 16}" cy="{ty + 17}" r="5" fill="{c["border"]}"/>')
    parts.append(t(tx + tw / 2, ty + 22, "learn-agent-with-ai", "mono faint", 12, anchor="middle"))
    ly = ty + 66
    for row in TERMINAL:
        spans = []
        for cls, s in row:
            if cls == "cursor":
                spans.append(f'<tspan class="accent">▍</tspan>')
            else:
                spans.append(f'<tspan class="{cls}">{escape(s)}</tspan>')
        parts.append(f'<text x="{tx + 22}" y="{ly}" class="mono" font-size="15" xml:space="preserve">'
                     + "".join(spans) + "</text>")
        ly += 28
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def loop(lang: str, theme: str) -> str:
    c, k = THEMES[theme], COPY[lang]
    W, H = 1280, 478
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" '
        f'role="img" aria-label="{escape(" → ".join(s[0] for s in k["steps"]))}">',
        style(c),
        "<defs>",
        f'<marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{c["faint"]}"/></marker>',
        f'<marker id="arrowAccent" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" '
        f'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="{c["accent"]}"/></marker>',
        "</defs>",
    ]
    m, gap, n = 24, 44, 5
    cw = (W - 2 * m - (n - 1) * gap) / n
    ch, cy = 138, 24
    centers = []
    for i, (title, l1, l2) in enumerate(k["steps"]):
        x = m + i * (cw + gap)
        centers.append(x + cw / 2)
        hi = i == 3   # 面试是闭环的核心节点，用强调色描边
        stroke = f'stroke="{c["accent"]}" stroke-width="1.5"' if hi else f'stroke="{c["border"]}"'
        parts.append(f'<rect x="{x:.1f}" y="{cy}" width="{cw:.1f}" height="{ch}" rx="12" fill="{c["panel"]}" {stroke}/>')
        parts.append(t(f"{x + 20:.1f}", cy + 33, f"0{i + 1}", "mono accent", 14, 600))
        parts.append(t(f"{x + 20:.1f}", cy + 66, title, "sans text", 24, 700))
        parts.append(t(f"{x + 20:.1f}", cy + 97, l1, "sans muted", 15))
        parts.append(t(f"{x + 20:.1f}", cy + 120, l2, "sans muted", 15))
        if i < n - 1:
            ax1, ax2, ay = x + cw + 6, x + cw + gap - 6, cy + ch / 2
            parts.append(f'<line x1="{ax1:.1f}" y1="{ay}" x2="{ax2:.1f}" y2="{ay}" stroke="{c["faint"]}" '
                         f'stroke-width="1.5" marker-end="url(#arrow)"/>')
    # 回流箭头：复习 → 学习
    y0, y1 = cy + ch + 6, cy + ch + 46
    xr, xl = centers[4], centers[1]
    parts.append(f'<path d="M{xr:.1f},{y0} V{y1 - 12} Q{xr:.1f},{y1} {xr - 12:.1f},{y1} H{xl + 12:.1f} '
                 f'Q{xl:.1f},{y1} {xl:.1f},{y1 - 12} V{y0 + 2}" fill="none" stroke="{c["accent"]}" '
                 f'stroke-width="1.5" stroke-dasharray="5 5" marker-end="url(#arrowAccent)"/>')
    label = k["loopback"]
    lw = text_width(label, 14) + 32
    mid = (xl + xr) / 2
    parts.append(f'<rect x="{mid - lw / 2:.1f}" y="{y1 - 14}" width="{lw:.1f}" height="28" rx="14" '
                 f'fill="{c["bg"]}" stroke="{c["accent"]}" stroke-opacity="0.45"/>')
    parts.append(t(f"{mid:.1f}", y1 + 5, label, "sans accent", 14, 500, anchor="middle"))
    # 桥接说明
    by = y1 + 52
    parts.append(f'<line x1="{m}" y1="{by - 4}" x2="{W - m}" y2="{by - 4}" stroke="{c["border"]}" '
                 f'stroke-dasharray="2 6"/>')
    bw = text_width(k["bridge"], 14.5) + 36
    parts.append(f'<rect x="{W / 2 - bw / 2:.1f}" y="{by - 17}" width="{bw:.1f}" height="26" fill="{c["bg"]}"/>')
    parts.append(t(W / 2, by + 1, k["bridge"], "sans faint", 14.5, anchor="middle"))
    # 底层：内容 + 引擎
    ly, lh = by + 26, 172
    half = (W - 2 * m - gap) / 2
    for j, (head, rows) in enumerate(((k["layer_title"][0], k["content"]), (k["layer_title"][1], k["engine"]))):
        x = m + j * (half + gap)
        parts.append(f'<rect x="{x:.1f}" y="{ly}" width="{half:.1f}" height="{lh}" rx="12" fill="{c["panel"]}" '
                     f'stroke="{c["border"]}"/>')
        parts.append(t(f"{x + 22:.1f}", ly + 34, head.upper() if lang == "en" else head, "sans text", 16, 700,
                       extra=' letter-spacing="0.6"' if lang == "en" else ""))
        for r, (code, desc) in enumerate(rows):
            yy = ly + 68 + r * 28
            parts.append(t(f"{x + 22:.1f}", yy, code, "mono accent", 15, 500))
            parts.append(t(f"{x + 186:.1f}", yy, desc, "sans muted", 15))
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def main():
    for lang in COPY:
        for theme in THEMES:
            (OUT / f"banner-{lang}-{theme}.svg").write_text(banner(lang, theme), encoding="utf-8")
            (OUT / f"loop-{lang}-{theme}.svg").write_text(loop(lang, theme), encoding="utf-8")
    print(f"已生成 8 个 SVG → {OUT}")


if __name__ == "__main__":
    main()
