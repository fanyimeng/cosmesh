"""CosMesh Round Table commands. All discussion state is local to the table."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import sys
import time
from datetime import datetime

from . import portable, room, table_names


DEFAULT_ROOT = Path.home() / ".local" / "share" / "cosmesh-roundtables"
RULES = """主持人用开场白说明讨论的初衷和想解决的问题，为整场圆桌定调。每席发言前先想一想，这个观点怎样回应开场白的宗旨和精神？可以质疑前提、提出不同意见或探索新方向。发现讨论偏题时，主动把话题带回初衷，主持人也应适时提醒。
围绕议题自由联想，鼓励有创造力、可检验的设想。可以回应任意一条发言，也可以独立提出新方向。
已有研究和数据须引用可核查的文献或原始记录，在论点旁给作者、年份及 DOI、ADS 或原文链接。原创构想说明依据和验证方式。
直说发现、疑点和建议。只保留影响判断的限定条件，省去客套和防御性声明。没有新信息时可以静默。
发言、概述和结论支持 Markdown 与 LaTeX 公式（行内 $...$，独立成行 $$...$$）。主持人逐条概述时直接陈述要点，句首不必重复发言席位名。
小图放在本桌 artifacts/ 下，用 ![图注](artifacts/席位/图.png) 引用。只用普通 PNG、JPEG 或 WebP 文件，每张不超过 2 MiB。
到第一个时间点由发起席主持收敛，梳理建议和分歧。到第二个时间点停止发言，由原主持人逐条整理纪要。
仅在收敛阶段，原主持人明确询问、其余各席均明确确认没有新意见后，才可用 finish --early 提前定稿。沉默和已读都不算确认。
圆桌只读来源 Thread。议事期间只在本桌记录发言和纪要。"""


def duration(raw):
    match = re.fullmatch(r"([1-9][0-9]{0,8})([smh]?)", raw)
    if not match:
        raise argparse.ArgumentTypeError("请用正整数秒或如 5m、3h 的时长。")
    return int(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[match[2]]


def stamp(t):
    return datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")


def read_text(path):
    return sys.stdin.read() if path == "-" else Path(path).expanduser().read_bytes().decode("utf-8")


def info(data):
    return {"name":data.get("name",data["id"]), "archived":data.get("archived",False),
            **{k: data[k] for k in ("id", "host", "thread", "topic", "interval", "rules")},
            **{k: stamp(data[k]) for k in ("created_at", "converge_at", "end_at")},
            "phase": room.phase(data), "seats": list(data["seats"]),
            "post_count": len(data["posts"]), "finalized": bool(data["conclusion"])}


def labeled(root, data):
    for row in table_names.listing(root):
        if row["id"] == data["id"]:
            return dict(data, name=row["name"], archived=row["archived"])
    return data


def next_poll(data, now):
    if room.phase(data, now) == "closed":
        return 0
    # Keep one clock across retries and independently joining sessions.
    start, step = data["created_at"], data["interval"]
    tick = start + (math.floor((now - start) / step) + 1) * step
    edge = data["converge_at"] if now < data["converge_at"] else data["end_at"]
    return max(.001, min(tick, edge) - now)


def check(data, seat, now):
    cursor = data["seats"].get(seat)
    if cursor is None:
        raise ValueError("请先以自己的席位名加入圆桌。")
    phase = room.phase(data, now)
    posts = [p for p in data["posts"] if p["seq"] > cursor["through"] and p["seat"] != seat]
    changed = phase != cursor["phase"]
    event = ("closed" if phase == "closed" else "phase" if changed else
             "posts" if posts else "idle")
    return dict(id=data["id"], seat=seat, host=data["host"], event=event,
                through=data["through"],
                phase=phase, phase_changed=changed, posts=posts,
                next_check_at=stamp(now + next_poll(data, now)),
                next_check_in=math.ceil(next_poll(data, now) * 1000) / 1000)


def poll(root, rid, seat, block=False, timeout=None):
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        data = room.unread(root, rid, seat)
        now = time.time()
        result = check(data, seat, now)
        if not block or result["event"] != "idle":
            return result
        delay = next_poll(data, now)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return dict(result, event="timeout")
            delay = min(delay, remaining)
        # There is no open room lock while the process sleeps.
        time.sleep(delay)


def read_source(data):
    tid = data["thread"]
    if not room.THREAD_ID.fullmatch(tid):
        raise ValueError("本桌没有有效的来源 Thread ID。")
    from ..threads import Workbench
    from ..thread_lifecycle import continuation
    # Only committed snapshots. Do not run store recovery, sync or CLI post-hooks.
    wb = Workbench()
    wb.load()
    packet = continuation(wb, tid, ready=True, fresh=False)
    if packet.get("thread") != tid:
        raise ValueError("来源 Thread 已变更，请先核实目标。")
    # Local execution coordinates are neither returned nor copied into the room.
    return {k: packet.get(k) for k in ("thread", "goal", "latest_summary", "recent")}


def markdown(data):
    parts = ["# " + data["topic"], "圆桌 " + data.get("name","") + " · " + data["id"] + " · 主持 " + data["host"],
             "开始收敛 " + stamp(data["converge_at"]) + " · 截止 " + stamp(data["end_at"])]
    if data["conclusion"]:
        parts += ["## 主持人结论", data["conclusion"]]
    for p in data["posts"]:
        title = "## #{} · {} · {}".format(p["seq"], p["seat"], stamp(p["at"]))
        parts.append(title)
        summary = data["summaries"].get(str(p["seq"]))
        if summary:
            parts += ["### 主持人概述", summary]
        # Preserve the exact post, including Markdown and line breaks.
        parts += ["### 发言原文", p["text"]]
    return "\n\n".join(parts) + "\n"


def replace(path, text):
    with portable.temporary(path.parent) as (tmp, f):
        f.write(text.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
        f.close()
        portable.publish(tmp, path, replace=True)


def host_only(data, seat):
    if seat != data["host"]:
        raise ValueError("只有发起本桌的主持席能汇编和定稿。")


def export(root, rid, seat):
    from .render import render_html
    host_only(room.snapshot(root, rid), seat)
    folder = root / rid
    with portable.exclusive(folder / ".render.lock"):
        data = labeled(root, room.snapshot(root, rid))
        html = render_html(data, artifacts_dir=folder / "artifacts")
        replace(folder / "ROUNDTABLE.md", markdown(data))
        replace(folder / "index.html", html)
        return dict(posts=len(data["posts"]), summaries=len(data["summaries"]),
                    finalized=bool(data["conclusion"]), html=str(folder / "index.html"),
                    document=str(folder / "ROUNDTABLE.md"))


def add_commands(commands):
    ap = commands.add_parser("roundtable", help="本机圆桌讨论和会议纪要", allow_abbrev=False)
    ap.add_argument("--root", type=Path, default=argparse.SUPPRESS, help="独立的圆桌资料目录")
    ap.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
    subs = ap.add_subparsers(dest="operation", required=True)
    for action in ("create","list","join","status","source","check","wait","post","mark","transcript",
                   "template","finish","export"):
        cmd = subs.add_parser(action, allow_abbrev=False)
        cmd.set_defaults(action="roundtable." + action)
        cmd.add_argument("--json", action="store_true", default=argparse.SUPPRESS)
        if action == "list":
            cmd.add_argument("--all", action="store_true", help="同时列出带日期的历史桌名")
            continue
        if action != "create":
            cmd.add_argument("id")
        if action not in {"status","source","transcript"}:
            cmd.add_argument("--seat", required=True)
        if action == "create":
            cmd.add_argument("--topic", required=True)
            cmd.add_argument("--name", help="主持人提炼的简短桌名，可直接用来加入")
            cmd.add_argument("--thread", default="")
            cmd.add_argument("--rules-file")
            cmd.add_argument("--interval", type=duration, default=300)
            cmd.add_argument("--converge-in", type=duration, required=True)
            cmd.add_argument("--end-in", type=duration, required=True)
        if action == "wait":
            cmd.add_argument("--timeout", type=duration)
        if action == "post":
            content = cmd.add_mutually_exclusive_group(required=True)
            content.add_argument("--body")
            content.add_argument("--file")
            cmd.add_argument("--key")
        if action == "mark":
            cmd.add_argument("--through", type=int, required=True)
            cmd.add_argument("--phase", required=True, choices=["discussion","convergence","closed"])
        if action == "finish":
            cmd.allow_abbrev = False  # Require the full opt-in flag for an early close.
            cmd.add_argument("--file", required=True)
            cmd.add_argument("--early", action="store_true",
                             help="仅收敛阶段，原主持人询问并确认全员没有新意见后提前定稿")


def run(args):
    root = Path(getattr(args, "root", DEFAULT_ROOT)).expanduser().absolute()
    resolved = root.resolve()
    if any((p / ".cosmesh" / "config.json").is_file() for p in (resolved, *resolved.parents)):
        raise ValueError("请在 CosMesh 工作库外选择独立的圆桌目录。")
    act = args.operation
    if act == "list":
        return [dict(r, end_at=stamp(r["end_at"])) for r in table_names.listing(root)
                if args.all or (not r["archived"] and r["phase"] != "closed")]
    if act == "create":
        custom = read_text(args.rules_file).strip() if args.rules_file else ""
        start = time.time()
        # Validate both local timestamps before publishing a permanent table header.
        stamp(start + args.converge_in)
        stamp(start + args.end_in)
        data = room.create(root, topic=args.topic, name=args.name, thread=args.thread, host=args.seat,
                           interval=args.interval, converge_at=start+args.converge_in,
                           end_at=start+args.end_in, rules=RULES + ("\n"+custom if custom else ""))
        where = "" if root == DEFAULT_ROOT else f"使用资料目录「{root}」，"
        invite = f"请用 CosMesh Skill，{where}加入圆桌「{data['name']}」，按桌内规则参与讨论。"
        out = dict(info(data), invitation=invite)
        if "replaces" in data:
            old = data["replaces"]
            out["previous"] = dict(old, backup=str(root / old["backup"]))
        return out
    # A name is for discovery. All stateful actions retain the ID returned on join.
    if act in {"join","status","source","transcript"}:
        rid = table_names.resolve(root, args.id)
    else:
        rid = args.id.upper()
        if not table_names.ID.fullmatch(rid):
            raise ValueError("请沿用入席时返回的 RT 编号，避免同名重开后串桌。")
    if act == "join":
        return info(labeled(root, room.join(root, rid, args.seat)))
    if act in {"check", "wait"}:
        return poll(root, rid, args.seat, act == "wait", getattr(args, "timeout", None))
    if act == "post":
        return room.post(root, rid, args.seat, read_text(args.file) if args.file else args.body, args.key)
    if act == "mark":
        return room.mark(root, rid, args.seat, args.through, args.phase)
    data = labeled(root, room.snapshot(root, rid))
    if act == "status":
        return info(data)
    if act == "source":
        return read_source(data)
    if act == "transcript":
        return dict(info(data), posts=data["posts"], summaries=data["summaries"], conclusion=data["conclusion"])
    host_only(data, args.seat)
    if act == "template":
        return dict(summaries={str(p["seq"]):data["summaries"].get(str(p["seq"]), "")
                               for p in data["posts"]}, conclusion=data["conclusion"])
    if act == "finish":
        minutes = json.loads(read_text(args.file))
        if isinstance(minutes, dict) and minutes.get("ok") is True:
            minutes = minutes.get("data")
        if not isinstance(minutes, dict) or set(minutes) != {"summaries", "conclusion"}:
            raise ValueError("请按 template 给出的格式填写每条概述与结论。")
        room.finalize(root, rid, args.seat, minutes["summaries"], minutes["conclusion"],
                      allow_early=args.early)
    return export(root, rid, args.seat)
