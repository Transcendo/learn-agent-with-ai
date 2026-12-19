#!/usr/bin/env python3
"""生成 README 配图：用无头 Chrome 把 HTML 渲染成 2 倍清晰度的 PNG。

    python3 docs/assets/build_assets.py            # 生成全部配图
    CHROME=/path/to/chrome python3 docs/assets/build_assets.py

输出（中英文 × 亮暗主题）：
    header-{zh,en}-{light,dark}.png   标题字标
    hero-{zh,en}-{light,dark}.png     一场编码面试的终端截图
    loop-{zh,en}-{light,dark}.png     学习闭环
    social-preview.png                仓库分享卡片（1280×640，在 GitHub 仓库设置里上传）
    logo.svg                          图标

只依赖 Python 标准库和本机的 Chrome / Chromium。之所以用 PNG 而不是 SVG：GitHub 把 SVG
当图片显示时只能用读者电脑上的字体，中文和等宽字体在不同系统上宽度不一，排版容易错位；
PNG 的字体和排版在每台电脑上都一样。README 通过 <picture> + prefers-color-scheme 切换亮暗版本。
修改文案、数字或配色后重新运行本脚本即可，不要手工编辑 PNG。
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from html import escape
from pathlib import Path

OUT = Path(__file__).resolve().parent
SCALE = 2

SANS = ("-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Segoe UI', 'PingFang SC', "
        "'Hiragino Sans GB', 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif")
MONO = ("ui-monospace, 'SF Mono', SFMono-Regular, Menlo, 'JetBrains Mono', Consolas, "
        "'PingFang SC', 'Noto Sans CJK SC', monospace")

# 颜色与 GitHub Primer 的亮/暗主题对齐，只用一个强调色（紫）。
THEMES = {
    "light": {
        "text": "#1f2328", "muted": "#59636e", "faint": "#8c959f", "accent": "#6e56cf",
        "ok": "#1a7f37", "warn": "#9a6700", "border": "#d1d9e0", "surface": "#ffffff",
        "bar": "#f6f8fa", "card": "#ffffff", "track": "#eaeef2",
        "stage": "linear-gradient(135deg, #f1edff 0%, #ecf2ff 55%, #f4f0ff 100%)",
        "stage_border": "#e4ddfb",
        "shadow": "0 18px 40px -12px rgba(76, 52, 168, .28), 0 2px 6px rgba(31, 35, 40, .06)",
        "pill": "#f3f0ff",
    },
    "dark": {
        "text": "#f0f6fc", "muted": "#9198a1", "faint": "#656c76", "accent": "#a594f9",
        "ok": "#3fb950", "warn": "#d29922", "border": "#3d444d", "surface": "#0d1117",
        "bar": "#151b23", "card": "#151b23", "track": "#262c36",
        "stage": "linear-gradient(135deg, #231a45 0%, #141c33 55%, #1d1838 100%)",
        "stage_border": "#2f2858",
        "shadow": "0 22px 48px -14px rgba(0, 0, 0, .7), 0 2px 6px rgba(0, 0, 0, .3)",
        "pill": "#221d3d",
    },
}

COPY = {
    "zh": {
        "lang": "zh-CN",
        "tagline": "和 AI 一起学 AI",
        "hero": {
            "label_w": 72,
            "cmd": "/interview type=coding focus=infra",
            "rows": [
                ("选题", "<code>q.infra.0016</code> · 编码 · 难度 3<br>"
                         "<span class='strong'>修复多轮 Agent 会话的 Prompt Cache 抖动</span>"),
                ("面试官", "故障现场已复制到 <code>learner/workspace/</code>。12 轮对话命中率 0%，<br>"
                           "首 Token 延迟逐轮膨胀。修掉 3 处根因，不许删业务信息。"),
            ],
            "work": "⋯ 你读事故日志、改 prompt_builder.py、跑测试 ⋯",
            "tests_label": "测试",
            "tests": "<span class='ok'>✓ 16/16 通过</span><span class='sp'></span>命中率 <b>0% → 87%</b>"
                     "<span class='sp'></span>输入成本 <b>−78%</b>",
            "follow_label": "追问",
            "follow": "为什么只修第一处时，命中率只到 16.5%？",
            "grade_label": "评分",
            "grade_note": "独立评分员按 rubric 判定",
            "rubric": [("ok", "前缀精确匹配"), ("ok", "静态系统提示"), ("ok", "工具序列化"), ("half", "历史只追加")],
            "logged": "已记录 · 「历史只追加」进入复习队列",
        },
        "steps": [
            ("诊断", "对照目标岗位", "找出能力差距"),
            ("学习", "工程手册分块讲", "讲完即时检验"),
            ("动手", "从零实现机制", "修复线上故障"),
            ("面试", "面试官只提问", "独立评分员打分"),
            ("复习", "间隔重复", "错题自动回流"),
        ],
        "loopback": "薄弱点与到期题回流",
        "social_sub": "Learn AI engineering, with AI",
        "social_stats": "59 个知识点 · 175 道面试题 · 16 个动手实验 · 零依赖",
    },
    "en": {
        "lang": "en",
        "tagline": "Learn AI engineering, with AI",
        "hero": {
            "label_w": 96,
            "cmd": "/interview type=coding focus=infra",
            "rows": [
                ("Pick", "<code>q.infra.0016</code> · coding · difficulty 3<br>"
                         "<span class='strong'>Fix prompt-cache thrashing in a multi-turn agent</span>"),
                ("Brief", "The incident is in <code>learner/workspace/</code>. Hit rate over 12 turns<br>"
                          "is 0% and TTFT grows every turn. Fix 3 root causes, keep all context."),
            ],
            "work": "⋯ you read the incident log, edit prompt_builder.py, run the tests ⋯",
            "tests_label": "Tests",
            "tests": "<span class='ok'>✓ 16/16 passed</span><span class='sp'></span>hit rate <b>0% → 87%</b>"
                     "<span class='sp'></span>input cost <b>−78%</b>",
            "follow_label": "Follow-up",
            "follow": "Why did fixing only the first bug lift the hit rate to just 16.5%?",
            "grade_label": "Grade",
            "grade_note": "scored on the rubric by an isolated grader",
            "rubric": [("ok", "exact prefix"), ("ok", "static prompt"), ("ok", "stable tools"), ("half", "append-only")],
            "logged": "Logged · “append-only” added to your review queue",
        },
        "steps": [
            ("Diagnose", "Measure gaps", "against a role"),
            ("Learn", "Short chunks,", "checked as you go"),
            ("Build", "Build mechanisms,", "fix broken systems"),
            ("Interview", "One agent asks,", "another one scores"),
            ("Recall", "Spaced repetition", "of weak spots"),
        ],
        "loopback": "Weak spots and due items flow back",
    },
}

LOGO = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64" width="{size}" height="{size}">
  <defs>
    <linearGradient id="lg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#8f7bf2"/><stop offset="1" stop-color="#5a3fd1"/>
    </linearGradient>
  </defs>
  <rect width="64" height="64" rx="16" fill="url(#lg)"/>
  <path d="M18.5 22.5 28 32l-9.5 9.5" fill="none" stroke="#fff" stroke-width="5"
        stroke-linecap="round" stroke-linejoin="round"/>
  <rect x="32" y="39" width="14" height="5" rx="2.5" fill="#fff"/>
  <path d="M46.5 12.5l2 5 5 2-5 2-2 5-2-5-5-2 5-2z" fill="#fff"/>
</svg>"""


def page(body: str, css: str, lang: str, w: int, h: int, bg: str = "transparent") -> str:
    return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:{w}px;height:{h}px;background:{bg};overflow:hidden}}
body{{font-family:{SANS};-webkit-font-smoothing:antialiased;text-rendering:geometricPrecision}}
code{{font-family:{MONO}}}
{css}
</style></head><body>{body}</body></html>"""


# ---------------------------------------------------------------- header
def header(lang: str, theme: str) -> tuple[str, int, int]:
    c, t = COPY[lang], THEMES[theme]
    w, h = 720, 216
    css = f"""
.wrap{{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center}}
.logo{{filter:drop-shadow(0 10px 18px rgba(90,63,209,.30))}}
h1{{margin-top:20px;font-size:46px;line-height:1.1;font-weight:700;letter-spacing:-.025em;color:{t['text']}}}
h1 .dim{{color:{t['faint']};font-weight:600}}
p{{margin-top:12px;font-size:20px;font-weight:500;letter-spacing:.01em;color:{t['accent']}}}
"""
    body = f"""<div class="wrap">
<div class="logo">{LOGO.format(size=64)}</div>
<h1>learn<span class="dim">-</span>agent<span class="dim">-</span>with<span class="dim">-</span>ai</h1>
<p>{escape(c['tagline'])}</p></div>"""
    return page(body, css, c["lang"], w, h), w, h


# ---------------------------------------------------------------- hero
def hero(lang: str, theme: str) -> tuple[str, int, int]:
    c, t = COPY[lang], THEMES[theme]
    hc = c["hero"]
    w, h = 880, 0                               # 高度由 fit() 量出
    lw = hc["label_w"]
    css = f"""
.stage{{border-radius:20px;background:{t['stage']};border:1px solid {t['stage_border']};padding:44px 48px}}
.win{{border-radius:12px;background:{t['surface']};border:1px solid {t['border']};box-shadow:{t['shadow']};overflow:hidden}}
.bar{{height:40px;display:flex;align-items:center;padding:0 16px;background:{t['bar']};
  border-bottom:1px solid {t['border']};position:relative}}
.bar i{{width:12px;height:12px;border-radius:50%;margin-right:8px;background:{t['track']};border:1px solid {t['border']}}}
.bar span{{position:absolute;left:0;right:0;text-align:center;font:500 13px {MONO};color:{t['faint']}}}
.term{{padding:22px 28px 26px;font:14px/1.72 {MONO};color:{t['text']}}}
.cmd{{color:{t['text']}}}
.pr{{color:{t['accent']};font-weight:700;margin-right:6px}}
.row{{display:flex;margin-top:12px}}
.lbl{{flex:0 0 {lw}px;color:{t['accent']};font-weight:600}}
.val{{flex:1;color:{t['text']}}}
.val code{{color:{t['muted']}}}
.strong{{font-weight:600}}
b{{font-weight:700}}
.ok{{color:{t['ok']}}}
.half{{color:{t['warn']}}}
.sp{{display:inline-block;width:22px}}
.dim{{color:{t['faint']}}}
.work{{margin:12px 0 0 {lw}px;color:{t['faint']}}}
.score{{display:inline-flex;align-items:center;gap:12px}}
.score b{{font-size:15px;color:{t['text']}}}
.meter{{display:inline-block;width:132px;height:8px;border-radius:4px;background:{t['track']};position:relative}}
.meter i{{position:absolute;left:0;top:0;bottom:0;width:85%;border-radius:4px;background:{t['accent']}}}
.rub span{{margin-right:18px}}
.cursor{{display:inline-block;width:9px;height:17px;background:{t['accent']};vertical-align:-3px;opacity:.85}}
"""
    rows = "".join(f'<div class="row"><div class="lbl">{escape(k)}</div><div class="val">{v}</div></div>'
                   for k, v in hc["rows"])
    rubric = "".join(f'<span class="{cls}">{"✓" if cls == "ok" else "◐"} {escape(x)}</span>'
                     for cls, x in hc["rubric"])
    body = f"""<div class="stage" data-fit><div class="win">
<div class="bar"><i></i><i></i><i></i><span>~/learn-agent-with-ai</span></div>
<div class="term">
<div class="cmd"><span class="pr">❯</span>{escape(hc['cmd'])}</div>
{rows}
<div class="work">{escape(hc['work'])}</div>
<div class="row"><div class="lbl">{escape(hc['tests_label'])}</div><div class="val">{hc['tests']}</div></div>
<div class="row"><div class="lbl">{escape(hc['follow_label'])}</div><div class="val">{escape(hc['follow'])}</div></div>
<div class="row"><div class="lbl">{escape(hc['grade_label'])}</div><div class="val">
  <span class="score"><b>0.85</b><span class="meter"><i></i></span><span class="dim">{escape(hc['grade_note'])}</span></span><br>
  <span class="rub">{rubric}</span><br>
  <span class="dim">{escape(hc['logged'])}</span></div></div>
<div class="cmd" style="margin-top:12px"><span class="pr">❯</span><span class="cursor"></span></div>
</div></div></div>"""
    return page(body, css, c["lang"], w, h), w, h


# ---------------------------------------------------------------- loop
def loop(lang: str, theme: str) -> tuple[str, int, int]:
    c, t = COPY[lang], THEMES[theme]
    w, h = 880, 214
    n, gap = 5, 26
    cw = (w - 2 - gap * (n - 1)) // n          # 卡片宽度
    ch = 124
    top = 4
    xs = [1 + i * (cw + gap) for i in range(n)]
    css = f"""
.card{{position:absolute;top:{top}px;width:{cw}px;height:{ch}px;border-radius:12px;background:{t['card']};
  border:1px solid {t['border']};padding:16px 16px 0}}
.num{{font:600 12px {MONO};color:{t['accent']};letter-spacing:.04em}}
.ttl{{margin-top:6px;font-size:19px;font-weight:650;color:{t['text']};letter-spacing:-.01em}}
.dsc{{margin-top:6px;font-size:13px;line-height:1.5;color:{t['muted']}}}
svg{{position:absolute;inset:0}}
.pill{{position:absolute;transform:translate(-50%,-50%);padding:5px 14px;border-radius:999px;font-size:13px;
  font-weight:500;color:{t['accent']};background:{t['pill']};border:1px solid {t['accent']}55;white-space:nowrap}}
"""
    cards = "".join(
        f'<div class="card" style="left:{x}px"><div class="num">0{i + 1}</div><div class="ttl">{escape(s[0])}</div>'
        f'<div class="dsc">{escape(s[1])}<br>{escape(s[2])}</div></div>'
        for i, (x, s) in enumerate(zip(xs, c["steps"])))
    mid = top + ch / 2
    arrows = "".join(
        f'<path d="M{xs[i] + cw + 6} {mid} H{xs[i + 1] - 8}" stroke="{t["faint"]}" stroke-width="1.5" fill="none" '
        f'marker-end="url(#ah)"/>' for i in range(n - 1))
    x_from, x_to = xs[4] + cw / 2, xs[1] + cw / 2
    yb, yr = top + ch + 6, h - 22
    back = (f'<path d="M{x_from} {yb} V{yr - 14} Q{x_from} {yr} {x_from - 14} {yr} H{x_to + 14} '
            f'Q{x_to} {yr} {x_to} {yr - 14} V{yb + 6}" stroke="{t["accent"]}" stroke-width="1.6" '
            f'stroke-dasharray="5 5" fill="none" marker-end="url(#aa)"/>')
    svg = f"""<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}">
<defs>
<marker id="ah" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
  <path d="M1 1 L8 5 L1 9" fill="none" stroke="{t['faint']}" stroke-width="1.6" stroke-linecap="round"
        stroke-linejoin="round"/></marker>
<marker id="aa" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
  <path d="M1 1 L8 5 L1 9" fill="none" stroke="{t['accent']}" stroke-width="1.6" stroke-linecap="round"
        stroke-linejoin="round"/></marker>
</defs>{arrows}{back}</svg>"""
    pill = f'<div class="pill" style="left:{(x_from + x_to) / 2}px;top:{yr}px">{escape(c["loopback"])}</div>'
    return page(svg + cards + pill, css, c["lang"], w, h), w, h


# ---------------------------------------------------------------- social preview
def social() -> tuple[str, int, int]:
    c = COPY["zh"]
    w, h = 1280, 640
    css = f"""
.bg{{position:absolute;inset:0;background:radial-gradient(900px 520px at 85% 10%, #2b2160 0%, rgba(43,33,96,0) 70%),
  radial-gradient(700px 480px at 0% 100%, #13294a 0%, rgba(19,41,74,0) 70%), #0d1117}}
.grid{{position:absolute;inset:0;background-image:radial-gradient(rgba(240,246,252,.08) 1px, transparent 1px);
  background-size:28px 28px;-webkit-mask-image:linear-gradient(90deg, transparent, #000 60%)}}
.in{{position:absolute;left:96px;top:0;bottom:0;display:flex;flex-direction:column;justify-content:center}}
h1{{margin-top:34px;font-size:76px;font-weight:700;letter-spacing:-.03em;color:#f0f6fc;line-height:1.05}}
h1 span{{color:#6e7681;font-weight:600}}
.t1{{margin-top:22px;font-size:38px;font-weight:600;color:#c4b8ff}}
.t2{{margin-top:8px;font-size:26px;color:#9198a1}}
.chips{{margin-top:40px;display:flex;gap:12px}}
.chips span{{font:500 20px {MONO};color:#e6edf3;padding:8px 16px;border-radius:10px;background:rgba(240,246,252,.06);
  border:1px solid rgba(240,246,252,.14)}}
.stats{{position:absolute;left:96px;bottom:52px;font-size:20px;color:#8b949e;letter-spacing:.01em}}
"""
    body = f"""<div class="bg"></div><div class="grid"></div>
<div class="in">{LOGO.format(size=88)}
<h1>learn<span>-</span>agent<span>-</span>with<span>-</span>ai</h1>
<div class="t1">{escape(c['tagline'])}</div><div class="t2">{escape(c['social_sub'])}</div>
<div class="chips"><span>/learn</span><span>/interview</span><span>/recall</span><span>/progress</span></div></div>
<div class="stats">{escape(c['social_stats'])}</div>"""
    return page(body, css, c["lang"], w, h, bg="#0d1117"), w, h


# ---------------------------------------------------------------- render
def find_chrome() -> str:
    env = os.environ.get("CHROME")
    candidates = [env] if env else []
    candidates += [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    ]
    candidates += [shutil.which(x) or "" for x in
                   ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge")]
    for c in candidates:
        if c and Path(c).exists():
            return c
    sys.exit("找不到 Chrome / Chromium。请安装，或用环境变量 CHROME 指定可执行文件路径。")


FIT_JS = """<script>addEventListener('load', () => {
  const el = document.querySelector('[data-fit]');
  document.body.setAttribute('data-h', Math.ceil(el.getBoundingClientRect().bottom));
});</script>"""


def chrome_cmd(chrome: str, tmp: Path, w: int, h: int) -> list[str]:
    return [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
            "--no-default-browser-check", f"--user-data-dir={tmp / 'profile'}",
            f"--force-device-scale-factor={SCALE}", "--default-background-color=00000000",
            f"--window-size={w},{h}"]


def fit(chrome: str, html: str, w: int, tmp: Path) -> tuple[str, int]:
    """先渲染一次量出 [data-fit] 元素的实际高度，图片高度刚好包住内容。"""
    probe = tmp / "probe.html"
    probe.write_text(html.replace("height:0px", "height:auto").replace("</body>", FIT_JS + "</body>"),
                     encoding="utf-8")
    r = subprocess.run(chrome_cmd(chrome, tmp, w, 2000) + ["--dump-dom", probe.as_uri()],
                       capture_output=True, text=True, timeout=120)
    m = re.search(r'data-h="(\d+)"', r.stdout)
    if not m:
        sys.exit(f"量取高度失败：\n{r.stderr[-2000:]}")
    h = int(m.group(1))
    return html.replace("height:0px", f"height:{h}px"), h


def render(chrome: str, html: str, w: int, h: int, out: Path, tmp: Path) -> None:
    if h == 0:
        html, h = fit(chrome, html, w, tmp)
    src = tmp / (out.stem + ".html")
    src.write_text(html, encoding="utf-8")
    cmd = chrome_cmd(chrome, tmp, w, h) + [f"--screenshot={out}", src.as_uri()]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not out.exists():
        sys.exit(f"渲染 {out.name} 失败：\n{r.stderr[-2000:]}")


def main() -> None:
    chrome = find_chrome()
    (OUT / "logo.svg").write_text(LOGO.format(size=64) + "\n", encoding="utf-8")
    jobs = []
    for lang in ("zh", "en"):
        for theme in ("light", "dark"):
            jobs.append((f"header-{lang}-{theme}.png", header(lang, theme)))
            jobs.append((f"hero-{lang}-{theme}.png", hero(lang, theme)))
            jobs.append((f"loop-{lang}-{theme}.png", loop(lang, theme)))
    jobs.append(("social-preview.png", social()))
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        for name, (html, w, h) in jobs:
            out = OUT / name
            if out.exists():
                out.unlink()
            render(chrome, html, w, h, out, tmp)
            print(f"{name:28s} {out.stat().st_size // 1024:>4d} KB")


if __name__ == "__main__":
    main()
