"""Single-file, offline reader for a Round Table snapshot."""

import re
import time
from datetime import datetime
from html import escape


# Solid backgrounds, each with at least 5:1 contrast against white.
_COLORS = ("#1356dc", "#be1271", "#00746b", "#c44200",
           "#693cda", "#146489", "#ae2630", "#455133")

_STYLE = """
*{box-sizing:border-box}
:root{color-scheme:light;--paper:#f5f7fb;--ink:#152039;--muted:#53617a;--line:#dbe1ed}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.6 -apple-system,
 BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;overflow-wrap:anywhere}
main{width:min(940px,92%);margin:auto;padding-bottom:64px}
.brand,.logo,.metadata,.toolbar,.choices,.byline,.identity,.foot,.status{display:flex;align-items:center}
.brand{padding:26px 0 18px;gap:12px;border-bottom:1px solid var(--line)}
.logo{font-size:20px;font-weight:750;letter-spacing:-.6px;gap:10px}
.id{margin-left:auto;color:var(--muted);font:13px ui-monospace,monospace}
.badge,.status{font-size:12px;font-weight:600;border-radius:7px;padding:2px 8px}
.badge{background:#ffedcb;color:#834000}
.status{background:#e4ebf9;color:#30497c;gap:6px;white-space:nowrap}
.status:before{content:"";background:currentColor;width:6px;height:6px;border-radius:50%}
.intro{padding:25px 0 20px}
h1,h2,p{margin:0}
h1{font-size:clamp(26px,3.7vw,36px);line-height:1.35;letter-spacing:-.02em;text-wrap:pretty}
.metadata{margin-top:18px;flex-wrap:wrap;gap:10px 22px;font-size:14px;font-variant-numeric:tabular-nums}
.metadata span{color:var(--muted);margin-right:6px;font-size:13px}
details{margin-top:14px;color:var(--muted);font-size:14px}
summary{cursor:pointer;width:fit-content}
details p{margin-top:8px}
.toolbar{position:sticky;top:0;z-index:1;justify-content:space-between;gap:8px;padding:14px 0;
 background:var(--paper);border-top:1px solid var(--line)}
h2{font-size:19px;line-height:1.45}
.count{display:inline-block;margin-left:9px;font-size:14px;color:var(--muted);font-weight:500}
.choices{flex:none;border:1px solid var(--line);border-radius:11px;padding:3px;gap:2px;background:#e8edf6}
button{background:none;border:0;border-radius:8px;cursor:pointer;color:#364661;font:inherit;
 font-size:14px;font-weight:600;line-height:1.45;padding:7px 15px}
button[aria-pressed="true"]{background:var(--ink);color:white}
button:not(:disabled):hover{text-decoration:underline;text-underline-offset:3px}
button:disabled{cursor:default;text-decoration:line-through}
:focus-visible{outline:3px solid #ecad16;outline-offset:2px}
.post{display:grid;grid-template-columns:44px minmax(0,1fr);gap:14px;margin:10px 0 25px}
.avatar{display:grid;place-items:center;background:var(--color);color:white;width:44px;height:44px;
 border-radius:50%;font-size:20px;font-weight:700}
.bubble{background:var(--color);color:white;border-radius:5px 20px 20px 20px;padding:16px 23px 19px}
.byline{gap:12px;justify-content:space-between}
.identity{gap:5px 10px;flex-wrap:wrap;min-width:0}
.identity strong{font-size:18px}
.role{font-size:12px;line-height:1.6;padding:0 6px;border-radius:6px;border:1px solid #ffffffad}
.bubble .choices{background:transparent;border-color:#ffffffa8;border-radius:10px}
.bubble button{color:white;padding:5px 14px;font-size:13px;border-radius:7px}
.bubble button[aria-pressed="true"]{background:white;color:var(--color)}
.body{white-space:pre-wrap;tab-size:4;line-height:1.8;text-align:start}
.bubble .body{margin:12px 0 15px}
.body a{color:inherit;text-decoration:underline;text-underline-offset:3px}
.phase{display:flex;align-items:center;gap:12px;font-size:13px;color:var(--muted);margin:20px 0}
.phase:before,.phase:after{content:"";height:1px;background:var(--line);flex:1}
.foot{font-size:13px;gap:4px 12px;flex-wrap:wrap;border-top:1px solid #ffffff59;
 padding-top:10px;font-variant-numeric:tabular-nums}
.stamp{margin-left:auto}
.conclusion{background:white;border:1px solid var(--line);border-radius:18px;padding:24px 28px}
.conclusion h2{margin-bottom:12px}
.empty{padding:36px 0;text-align:center;color:var(--muted)}
footer{margin-top:30px;text-align:center;color:var(--muted);font-size:13px}
@media(max-width:630px){
 .brand{padding:17px 0 13px;gap:7px;flex-wrap:wrap}.logo{font-size:17px;gap:6px}
 .logo svg{width:26px;height:26px}.id{font-size:11px}.intro{padding:19px 0 16px}
 .metadata{font-size:13px;gap:7px 14px}.toolbar{padding:10px 0}
 h2{font-size:17px}.count{margin-left:5px;font-size:13px}button{font-size:13px;padding:7px 10px}
 .post{grid-template-columns:30px minmax(0,1fr);gap:8px;margin:7px 0 18px}
 .avatar{width:30px;height:30px;font-size:15px}
 .bubble{padding:12px 14px 14px;border-radius:4px 16px 16px 16px}
 .identity strong{font-size:16px}.byline{gap:6px;flex-wrap:wrap}.bubble button{padding:6px 10px}
 .bubble .body{font-size:15px;margin:10px 0 12px}.foot{font-size:12px;gap:5px 8px}
 .conclusion{padding:16px}
}
@media print{
 .toolbar{position:static}.choices{display:none}body{background:white}
 .bubble,.avatar,.role,.foot{background:white;color:black;border:1px solid #999}
 .foot{border-width:1px 0 0}.post{break-inside:avoid}
}
"""

_SCRIPT = """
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

_LOGO = """<svg aria-hidden="true" width="32" height="32" viewBox="0 0 32 32">
<path fill="#1356dc" d="M15 1a14 14 0 0 0-14 14h9a5 5 0 0 1 5-5z"/>
<path fill="#be1271" d="M17 1a14 14 0 0 1 14 14h-9a5 5 0 0 0-5-5z"/>
<path fill="#00746b" d="M1 17a14 14 0 0 0 14 14v-9a5 5 0 0 1-5-5z"/>
<path fill="#c44200" d="M17 31a14 14 0 0 0 14-14h-9a5 5 0 0 1-5 5z"/></svg>"""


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


def _text(value):
    """Preserve verbatim text, activating only well-known reference URLs."""
    pattern = r"https://(?:doi\.org/10\.\d{4,9}/|arxiv\.org/abs/|ui\.adsabs\.harvard\.edu/abs/)[-a-zA-Z0-9_.+%/:()]+"
    def link(m):
        url = m[0].rstrip(".,")
        return f'<a href="{url}" target="_blank" rel="noopener noreferrer">{url}</a>' + m[0][len(url):]
    return re.sub(pattern, link, escape(value))


def _post(post, host, summary, color):
    seq = int(post["seq"])
    seat = post["seat"]
    role = '<span class="role">主持人</span>' if seat == host else ""
    has_summary = bool(summary.strip())
    hidden = " hidden" if has_summary else ""
    brief = source = ""
    if has_summary:
        brief = f'<p class="body summary" dir="auto">{_text(summary)}</p>'
        source = f'<span class="summary">主持人 {escape(host)} 会后撰写的概述</span>'
    original = "发言原文" if has_summary else "发言原文 · 暂无概述"
    return f"""
<article class="post" id="post-{seq}" style="--color:{color}">
  <div class="avatar" aria-hidden="true">{escape(seat[:1].upper())}</div>
  <div class="bubble">
    <div class="byline">
      <div class="identity"><strong><bdi>{escape(seat)}</bdi></strong>{role}</div>
      {_choices(has_summary, seq)}
    </div>
    {brief}<p class="body original" dir="auto"{hidden}>{_text(post["text"])}</p>
    <div class="foot">
      {source}<span class="original"{hidden}>{original}</span>
      <span class="stamp">#{seq:02d} · {_time(post["at"])}</span>
    </div>
  </div>
</article>"""


def render_html(data: dict) -> str:
    """Render escaped text only. All switches operate on this frozen snapshot."""
    now = time.time()
    state = "已定稿" if data["conclusion"] else "待主持人整理" if now >= data["end_at"] else (
        "收敛中" if now >= data["converge_at"] else "讨论中")
    topic = escape(data["topic"])
    host = data["host"]
    name = escape(data.get("name", ""))
    demo = '<span class="badge">示例</span>' if data.get("demo") else ""
    # A later join must not change the colours of existing speakers on re-export.
    seats = dict.fromkeys([host, *(p["seat"] for p in data["posts"])])
    colors = {name: _COLORS[i % len(_COLORS)] for i, name in enumerate(seats)}
    posts = []
    any_summary = False
    convergence = False
    for post in data["posts"]:
        if not convergence and post["at"] >= data["converge_at"]:
            convergence = True
            posts.append('<div class="phase">开始收敛 · ' + _time(data["converge_at"]) + '</div>')
        summary = data["summaries"].get(str(post["seq"]), "")
        any_summary |= bool(summary.strip())
        posts.append(_post(post, host, summary, colors[post["seat"]]))
    details = ""
    if data["rules"] or data["thread"]:
        thread = f'<p>Thread　{escape(data["thread"])}</p>' if data["thread"] else ""
        details = (f'<details><summary>会议详情</summary>{thread}'
                   f'<p class="body">{escape(data["rules"])}</p></details>')
    conclusion = ""
    if data["conclusion"].strip():
        conclusion = ('<section class="conclusion"><h2>最终结论</h2>'
                      f'<p class="body" dir="auto">{_text(data["conclusion"])}</p></section>')
    transcript = "".join(posts) or '<p class="empty">暂无发言</p>'
    choices = _choices(any_summary) if posts else ""
    interval = data["interval"]
    period = f"{interval // 60} 分钟" if interval % 60 == 0 else f"{interval} 秒"
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{topic} · Round Table</title>
<style>{_STYLE}</style>
<noscript><style>.choices,.summary{{display:none}}.original[hidden]{{display:block}}</style></noscript>
</head>
<body>
<main>
<header>
  <div class="brand">
    <div class="logo">{_LOGO}Round Table</div>{demo}
    <span class="id">{escape(data["id"])}</span><span class="status">{state}</span>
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
