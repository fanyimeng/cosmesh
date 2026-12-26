"""Single-file, offline reader for a Round Table snapshot."""

import re
import time
from datetime import datetime
from html import escape
from pathlib import Path

from ._markdown import render_markdown


# Both themes use these white-on-colour pairs for avatars and selected buttons.
_COLORS = ("#2563eb", "#d61f69", "#047857", "#c2410c",
           "#7c3aed", "#0e7490", "#dc2626", "#4d7c0f")

_STYLE = """
*{box-sizing:border-box}
:root,[data-theme="dark"]{
 color-scheme:dark;
 --paper:#0b0d11;
 --surface:#12151d;
 --surface-2:#171c27;
 --toolbar-bg:rgba(11,13,17,.88);
 --ink:#dde4f0;
 --ink-strong:#f4f7fc;
 --muted:#7f8ca3;
 --line:#1e2533;
 --line-soft:rgba(255,255,255,.07);
 --code-bg:rgba(255,255,255,.065);
 --code-border:rgba(255,255,255,.10);
 --code-ink:#d6e4fb;
 --pre-bg:#0d1017;
 --status-bg:#141d2e;
 --status-ink:#89b4fa;
 --status-border:#21314d;
 --pill-bg:#141822;
 --pill-active-bg:#eef2fa;
 --pill-active-ink:#0b0d11;
 --card-shadow:0 1px 0 rgba(255,255,255,.03),0 8px 24px rgba(0,0,0,.26);
 --bubble-tint-start:22%;
 --bubble-tint-mid:11%;
 --bubble-tint-end:7%;
 --bubble-border-mix:48%;
 --avatar-halo:26%;
 --name-mix:78%;
 --name-base:#ffffff;
 --link-mix:74%;
 --link-base:#ffffff;
 --seat-0:#3b82f6;--seat-1:#ec4899;--seat-2:#10b981;--seat-3:#f59e0b;
 --seat-4:#a855f7;--seat-5:#06b6d4;--seat-6:#ef4444;--seat-7:#84cc16;
}
[data-theme="light"]{
 color-scheme:light;
 --paper:#f7f8fa;
 --surface:#ffffff;
 --surface-2:#f1f4f9;
 --toolbar-bg:rgba(247,248,250,.90);
 --ink:#252f3f;
 --ink-strong:#0f172a;
 --muted:#64728a;
 --line:#e4e8f0;
 --line-soft:rgba(15,23,42,.07);
 --code-bg:#f2f4f8;
 --code-border:#dfe5ef;
 --code-ink:#1e293b;
 --pre-bg:#f4f6fa;
 --status-bg:#eef3fc;
 --status-ink:#2454b5;
 --status-border:#d7e3f9;
 --pill-bg:#eef1f6;
 --pill-active-bg:#161e2e;
 --pill-active-ink:#ffffff;
 --card-shadow:0 1px 2px rgba(15,23,42,.04),0 6px 18px rgba(15,23,42,.03);
 --bubble-tint-start:15%;
 --bubble-tint-mid:7.5%;
 --bubble-tint-end:4.5%;
 --bubble-border-mix:44%;
 --avatar-halo:22%;
 --name-mix:92%;
 --name-base:#0f172a;
 --link-mix:86%;
 --link-base:#0f172a;
 """ + "".join(f"--seat-{i}:{color};" for i, color in enumerate(_COLORS)) + """
}
body{margin:0;background:var(--paper);color:var(--ink);font:15.5px/1.72 -apple-system,
 BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
 -webkit-font-smoothing:antialiased;overflow-wrap:anywhere;
 transition:background-color .18s ease,color .18s ease}
main{width:min(860px,92%);margin:auto;padding-bottom:72px}
.brand,.logo,.metadata,.toolbar,.choices,.byline,.identity,.foot,.status{display:flex;align-items:center}
.brand{padding:28px 0 18px;gap:10px;border-bottom:1px solid var(--line)}
.logo{font-size:18px;font-weight:700;letter-spacing:-.4px;gap:9px;color:var(--ink-strong)}
.id{margin-left:auto;color:var(--muted);font:12.5px ui-monospace,SFMono-Regular,Menlo,monospace}
.status{font-size:12px;font-weight:600;border-radius:7px;padding:3px 9px;
 background:var(--status-bg);color:var(--status-ink);border:1px solid var(--status-border);
 gap:6px;white-space:nowrap}
.badge{font-size:12px;color:var(--muted)}
.status:before{content:"";background:currentColor;width:5.5px;height:5.5px;border-radius:50%}
.theme-toggle{font-size:12px;font-weight:600;border-radius:7px;padding:3px 10px;line-height:1.5;
 background:var(--surface);color:var(--muted);border:1px solid var(--line);cursor:pointer;
 transition:color .15s ease,border-color .15s ease,background-color .15s ease}
.theme-toggle:hover{color:var(--ink-strong);border-color:var(--muted);text-decoration:none}
.intro{padding:28px 0 22px}
h1,h2,p{margin:0}
h1{font-size:clamp(24px,3.3vw,32px);line-height:1.38;letter-spacing:-.022em;font-weight:720;
 text-wrap:pretty;color:var(--ink-strong)}
.metadata{margin-top:16px;flex-wrap:wrap;gap:8px 20px;font-size:13.5px;font-variant-numeric:tabular-nums;color:var(--ink)}
.metadata span{color:var(--muted);margin-right:6px;font-size:12.5px}
details{margin-top:14px;color:var(--muted);font-size:13.5px}
summary{cursor:pointer;width:fit-content;transition:color .15s ease}
summary:hover{color:var(--ink)}
details p{margin-top:8px}
.rules-text{white-space:pre-wrap;line-height:1.75;color:var(--muted)}
.toolbar{position:sticky;top:0;z-index:2;justify-content:space-between;gap:8px;padding:13px 0;
 background:var(--toolbar-bg);backdrop-filter:blur(12px);border-top:1px solid var(--line)}
h2{font-size:17.5px;font-weight:680;letter-spacing:-.01em;line-height:1.45;color:var(--ink-strong)}
.count{display:inline-block;margin-left:8px;font-size:13.5px;color:var(--muted);font-weight:500}
.choices{flex:none;border:1px solid var(--line);border-radius:10px;padding:2.5px;gap:2px;background:var(--pill-bg)}
button{background:none;border:0;border-radius:7.5px;cursor:pointer;color:var(--muted);font:inherit;
 font-size:13px;font-weight:600;line-height:1.45;padding:5.5px 13px;
 transition:background-color .15s ease,color .15s ease}
.choices button[aria-pressed="true"]{background:var(--pill-active-bg);color:var(--pill-active-ink)}
.choices button:not(:disabled):hover{color:var(--ink-strong)}
.choices button[aria-pressed="true"]:hover{color:var(--pill-active-ink)}
button:disabled{cursor:default;text-decoration:line-through;opacity:.45}
:focus-visible{outline:2.5px solid var(--seat-0);outline-offset:2px}
.post{display:grid;grid-template-columns:36px minmax(0,1fr);gap:14px;margin:12px 0 20px}
.avatar{display:grid;place-items:center;background:var(--color);color:#ffffff;
 box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) var(--avatar-halo),transparent);
 width:36px;height:36px;border-radius:50%;font-size:15.5px;font-weight:750;margin-top:2px}
.bubble{background:var(--surface);
 background:linear-gradient(90deg,
  color-mix(in srgb,var(--accent) var(--bubble-tint-start),var(--surface)) 0%,
  color-mix(in srgb,var(--accent) var(--bubble-tint-mid),var(--surface)) 32%,
  color-mix(in srgb,var(--accent) var(--bubble-tint-end),var(--surface)) 100%);
 border:1px solid color-mix(in srgb,var(--accent) var(--bubble-border-mix),var(--line));
 border-left:5px solid var(--accent);
 color:var(--ink);border-radius:4px 14px 14px 14px;padding:18px 24px 16px;
 box-shadow:var(--card-shadow);
 transition:background-color .18s ease,border-color .18s ease}
.byline{gap:10px;justify-content:space-between}
.identity{gap:4px 8px;flex-wrap:wrap;min-width:0}
.identity strong{font-size:16px;font-weight:700;letter-spacing:-.01em;
 color:color-mix(in srgb,var(--accent) var(--name-mix),var(--name-base))}
.role{font-size:11.5px;font-weight:600;line-height:1.5;padding:1px 7px;border-radius:5px;
 color:color-mix(in srgb,var(--accent) var(--name-mix),var(--name-base));
 background:color-mix(in srgb,var(--accent) 16%,transparent);
 border:1px solid color-mix(in srgb,var(--accent) 38%,transparent)}
.bubble .choices{background:var(--pill-bg);border-color:color-mix(in srgb,var(--accent) 24%,var(--line));border-radius:9px;padding:2px}
.bubble button{color:var(--muted);padding:4px 11px;font-size:12.5px;border-radius:6.5px}
.bubble button[aria-pressed="true"]{background:var(--color);color:#ffffff}
.bubble button[aria-pressed="true"]:hover{color:#ffffff}
.body{line-height:1.8;text-align:start}
.bubble .body{margin:12px 0 14px}
.body a{color:color-mix(in srgb,var(--accent,var(--seat-0)) var(--link-mix),var(--link-base));
 text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:3px}
.body a:hover{opacity:.82}
/* Markdown typography */
.md > *:first-child{margin-top:0}
.md > *:last-child{margin-bottom:0}
.md p{margin:0 0 .72em}
.md h3,.md h4{margin:1.2em 0 .45em;line-height:1.4;font-weight:680;color:var(--ink-strong)}
.md h3{font-size:1.05em}
.md h4{font-size:.98em}
.md ul,.md ol{margin:.35em 0 .82em;padding-left:1.45em}
.md li{margin:.26em 0}
.md li > ul,.md li > ol{margin:.22em 0 .32em}
.md li > p{margin:0 0 .32em}
.md li > p:last-child{margin-bottom:0}
.md strong{font-weight:680;color:var(--ink-strong)}
.md code{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.86em;
 padding:.1em .38em;border-radius:5px;word-break:break-word;
 background:var(--code-bg);border:1px solid var(--code-border);color:var(--code-ink)}
.md pre{margin:.75em 0;padding:12px 14px;border-radius:10px;overflow-x:auto;font-size:.85em;line-height:1.58;
 background:var(--pre-bg);border:1px solid var(--line);color:var(--code-ink)}
.md pre code{padding:0;background:none;border:0;font-size:inherit}
.md blockquote{margin:.7em 0;padding:.2em 0 .2em 14px;
 border-left:2.5px solid color-mix(in srgb,var(--accent,var(--seat-0)) 55%,var(--line));color:var(--muted)}
.table-wrap{overflow-x:auto}
.md table{width:100%;border-collapse:collapse;margin:.8em 0;font-size:.92em}
.md th,.md td{padding:6px 10px;border:1px solid var(--line);text-align:left}
.md hr{border:0;border-top:1px solid var(--line);margin:1.1em 0}
.md-fig{max-width:100%;margin:1em auto;text-align:center;break-inside:avoid}
.md-fig img{display:block;margin:auto;max-width:100%;height:auto;border:1px solid var(--line);
 border-radius:10px}
.md-fig figcaption{margin-top:.45em;color:var(--muted);font-size:.87em;line-height:1.5}
.md-fig figcaption:empty{display:none}
.bubble .md h3{color:color-mix(in srgb,var(--accent) var(--name-mix),var(--name-base));
 padding-bottom:4px;border-bottom:1px solid var(--line-soft)}
/* Conclusion card */
.conclusion{margin-top:28px;background:var(--surface);border:1px solid var(--line);
 border-radius:16px;padding:30px 34px;box-shadow:var(--card-shadow);
 transition:background-color .18s ease,border-color .18s ease}
.conclusion > h2{margin-bottom:16px;font-size:20px;padding-bottom:12px;border-bottom:1px solid var(--line);color:var(--ink-strong)}
.conclusion .md h3{font-size:16.5px;color:color-mix(in srgb,var(--seat-0) var(--name-mix),var(--name-base));margin-top:1.35em;padding-bottom:5px;border-bottom:1px solid var(--line)}
/* MathML typography */
math{font-family:math,"STIX Two Math","Cambria Math","Latin Modern Math","Apple Symbols",serif;
 font-size:1.05em;line-height:1.2;color:var(--ink-strong)}
math mi[mathvariant="bold"]{font-weight:700;font-style:normal}
.math-block{margin:.85em 0;overflow-x:auto;overflow-y:hidden;padding:8px 0;text-align:center}
.math-block math{font-size:1.14em;min-width:max-content;margin-inline:auto}
@media(prefers-reduced-motion:reduce){*{transition:none!important}}
.phase{display:flex;align-items:center;gap:12px;font-size:12.5px;color:var(--muted);margin:26px 0}
.phase:before,.phase:after{content:"";height:1px;background:var(--line);flex:1}
.foot{font-size:12.5px;gap:4px 12px;flex-wrap:wrap;color:var(--muted);
 border-top:1px solid var(--line-soft);padding-top:9px;font-variant-numeric:tabular-nums}
.stamp{margin-left:auto}
.empty{padding:36px 0;text-align:center;color:var(--muted)}
footer{margin-top:34px;text-align:center;color:var(--muted);font-size:12.5px}
@media(max-width:630px){
 .brand{padding:18px 0 13px;gap:7px;flex-wrap:wrap}.logo{font-size:16.5px;gap:6px}
 .logo svg{width:24px;height:24px}.id{font-size:11px}.intro{padding:20px 0 16px}
 .metadata{font-size:13px;gap:6px 14px}.toolbar{padding:10px 0}
 h2{font-size:16.5px}.count{margin-left:5px;font-size:12.5px}button{font-size:12.5px;padding:5.5px 10px}
 .post{grid-template-columns:28px minmax(0,1fr);gap:9px;margin:8px 0 16px}
 .avatar{width:28px;height:28px;font-size:13px}
 .bubble{padding:13px 15px 12px;border-radius:4px 12px 12px 12px}
 .identity strong{font-size:14.5px}.byline{gap:6px;flex-wrap:wrap}.bubble button{padding:4px 9px}
 .bubble .body{font-size:14.5px;margin:10px 0 12px}.foot{font-size:11.5px;gap:5px 8px}
 .conclusion{padding:20px 18px}
}
@media(max-width:370px){
 .id{order:1;width:100%}.status{margin-left:auto}
}
@media print{
 *{transition:none!important}
 :root,[data-theme="dark"],[data-theme="light"]{
  color-scheme:light;--paper:#fff;--surface:#fff;--ink:#111;--ink-strong:#000;--muted:#444;
  --line:#ccc;--line-soft:#ddd;--code-bg:#f2f4f8;--code-border:#ccc;--code-ink:#000;--card-shadow:none}
 .toolbar{position:static;background:white}.choices,.theme-toggle{display:none}
 .bubble,.avatar,.role,.md pre{background:white;color:black;box-shadow:none}
 .math-block,.table-wrap,.md pre{overflow:visible}
 .identity strong,.bubble .md h3,.conclusion .md h3,.body a{color:black}
 .post{break-inside:avoid}
}
"""

_SCRIPT = """
const rootEl = document.documentElement;
const themeBtn = document.getElementById('theme-toggle');
function applyTheme(theme) {
  rootEl.dataset.theme = theme;
  if (themeBtn) {
    themeBtn.textContent = theme === 'dark' ? '浅色' : '深色';
  }
}
try {
  const saved = localStorage.getItem('rt-theme');
  if (saved === 'light' || saved === 'dark') applyTheme(saved);
} catch {}
if (themeBtn) {
  themeBtn.addEventListener('click', () => {
    const next = rootEl.dataset.theme === 'dark' ? 'light' : 'dark';
    applyTheme(next);
    try { localStorage.setItem('rt-theme', next); } catch {}
  });
}
const posts = [...document.querySelectorAll('.post')];
const globalChoices = document.querySelector('.toolbar .choices');
function mark(group, mode) {
  for (const button of group.querySelectorAll('button')) {
    button.setAttribute('aria-pressed', String(button.dataset.mode === mode));
  }
}
function change(post, mode) {
  if (mode === 'summary' && !post.querySelector('.summary')) return;
  for (const item of post.querySelectorAll('.summary, .original')) {
    item.hidden = !item.classList.contains(mode);
  }
  mark(post.querySelector('.choices'), mode);
}
document.addEventListener('click', event => {
  const button = event.target.closest('button[data-mode]');
  if (!button || button.disabled) return;
  const post = button.closest('.post');
  const mode = button.dataset.mode;
  if (post) change(post, mode);
  else posts.forEach(item => change(item, mode));
  const modes = new Set(posts.filter(p => p.querySelector('.summary'))
    .map(p => p.querySelector('.summary').hidden ? 'original' : 'summary'));
  mark(globalChoices, modes.size > 1 ? null : modes.has('summary') ? 'summary' : 'original');
});
"""

_LOGO = """<svg aria-hidden="true" width="28" height="28" viewBox="0 0 32 32">
<path fill="var(--seat-0)" d="M15 1a14 14 0 0 0-14 14h9a5 5 0 0 1 5-5z"/>
<path fill="var(--seat-1)" d="M17 1a14 14 0 0 1 14 14h-9a5 5 0 0 0-5-5z"/>
<path fill="var(--seat-2)" d="M1 17a14 14 0 0 0 14 14v-9a5 5 0 0 1-5-5z"/>
<path fill="var(--seat-3)" d="M17 31a14 14 0 0 0 14-14h-9a5 5 0 0 1-5 5z"/></svg>"""


def _choices(has_summary, seq=None):
    prefix = "全部" if seq is None else ""
    label = "全部发言" if seq is None else f"第 {int(seq)} 条发言"
    disabled = "" if has_summary else ' disabled title="暂无概述"'
    return (
        f'<div class="choices" role="group" aria-label="{label}显示方式">'
        f'<button type="button" data-mode="summary" aria-pressed="{str(has_summary).lower()}"'
        f'{disabled}>{prefix}概述</button>'
        f'<button type="button" data-mode="original" aria-pressed="{str(not has_summary).lower()}">'
        f'{prefix}原文</button></div>'
    )


def _time(timestamp):
    date = datetime.fromtimestamp(timestamp).astimezone()
    return f'<time datetime="{date.isoformat()}">{date:%Y-%m-%d %H:%M:%S}</time>'


def _summary_text(summary, seat):
    """Trim only an explicit prefix in the reader. Keep the stored minutes verbatim."""
    text = summary.strip()
    prefix = rf"^{re.escape(seat)}(?:[ \t]*[:：]\s*|[ \t]+)"
    return re.sub(prefix, "", text, count=1) or text


def _post(post, host, summary, index, artifacts_dir):
    seq = int(post["seq"])
    seat = post["seat"]
    role = '<span class="role">主持人</span>' if seat == host else ""
    summary = _summary_text(summary, seat)
    has_summary = bool(summary)
    hidden = " hidden" if has_summary else ""
    brief = source = ""
    if has_summary:
        brief = f'<div class="body md summary" dir="auto">{render_markdown(summary, artifacts_dir)}</div>'
        source = '<span class="summary">会后概述</span>'
    original = "发言原文" if has_summary else "发言原文 · 暂无概述"
    return f"""
<article class="post" id="post-{seq}" style="--color:{_COLORS[index]};--accent:var(--seat-{index})">
  <div class="avatar" aria-hidden="true">{escape(seat[:1].upper())}</div>
  <div class="bubble">
    <div class="byline">
      <div class="identity"><strong><bdi>{escape(seat)}</bdi></strong>{role}</div>
      {_choices(has_summary, seq)}
    </div>
    {brief}<div class="body md original" dir="auto"{hidden}>{render_markdown(post["text"], artifacts_dir)}</div>
    <div class="foot">
      {source}<span class="original"{hidden}>{original}</span>
      <span class="stamp">#{seq:02d} · {_time(post["at"])}</span>
    </div>
  </div>
</article>"""


def render_html(data: dict, artifacts_dir=None) -> str:
    """Only the caller can supply a trusted image root, never a snapshot field."""
    if artifacts_dir is not None:
        artifacts_dir = Path(artifacts_dir)
        if artifacts_dir.name != "artifacts" or artifacts_dir.parent.name != data["id"]:
            artifacts_dir = None
    now = time.time()
    state = "已定稿" if data["conclusion"] else "待主持人整理" if now >= data["end_at"] else (
        "收敛中" if now >= data["converge_at"] else "讨论中")
    topic = escape(data["topic"])
    host = data["host"]
    name = escape(data.get("name", ""))
    demo = '<span class="badge">示例</span>' if data.get("demo") else ""
    # A later join must not change the colours of existing speakers on re-export.
    seats = dict.fromkeys([host, *(p["seat"] for p in data["posts"])])
    colors = {seat: i % len(_COLORS) for i, seat in enumerate(seats)}
    posts = []
    any_summary = False
    convergence = False
    for post in data["posts"]:
        if not convergence and post["at"] >= data["converge_at"]:
            convergence = True
            posts.append('<div class="phase">开始收敛 · ' + _time(data["converge_at"]) + '</div>')
        summary = data["summaries"].get(str(post["seq"]), "")
        any_summary |= bool(summary.strip())
        posts.append(_post(post, host, summary, colors[post["seat"]], artifacts_dir))
    details = ""
    if data["rules"] or data["thread"]:
        thread = f'<p>Thread　{escape(data["thread"])}</p>' if data["thread"] else ""
        details = (f'<details><summary>会议详情</summary>{thread}'
                   f'<p class="rules-text">{escape(data["rules"])}</p></details>')
    conclusion = ""
    if data["conclusion"].strip():
        conclusion = ('<section class="conclusion"><h2>最终结论</h2>'
                      f'<div class="body md" dir="auto">{render_markdown(data["conclusion"], artifacts_dir)}</div></section>')
    transcript = "".join(posts) or '<p class="empty">暂无发言</p>'
    choices = _choices(any_summary) if posts else ""
    interval = data["interval"]
    period = f"{interval // 60} 分钟" if interval % 60 == 0 else f"{interval} 秒"
    return f"""<!doctype html>
<html lang="zh-CN" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; base-uri 'none'; form-action 'none'">
<title>{topic} · Round Table</title>
<style>{_STYLE}</style>
<noscript><style>.choices,.summary,.theme-toggle{{display:none}}.original[hidden]{{display:block}}</style></noscript>
</head>
<body>
<main>
<header>
  <div class="brand">
    <div class="logo">{_LOGO}Round Table</div>{demo}
    <span class="id">{escape(data["id"])}</span><span class="status">{state}</span>
    <button type="button" class="theme-toggle" id="theme-toggle" aria-label="切换深浅色背景">浅色</button>
  </div>
  <div class="intro">
    <h1>{topic}</h1>
    <div class="metadata">
      <div><span>桌名</span>{name or escape(data["id"])}</div>
      <div><span>主持人</span><bdi>{escape(host)}</bdi></div>
      <div><span>开始</span>{_time(data["created_at"])}</div>
      <div><span>开始收敛</span>{_time(data["converge_at"])}</div>
      <div><span>截止</span>{_time(data["end_at"])}</div>
      <div><span>巡查</span>每 {period}</div>
    </div>
    {details}
  </div>
</header>
<div class="toolbar"><h2>发言记录<span class="count">{len(data["posts"])} 条</span></h2>{choices}</div>
{transcript}
{conclusion}
<footer>离线快照 · {_time(now)} 导出 · 本机时间</footer>
</main>
<script>{_SCRIPT}</script>
</body></html>
"""
