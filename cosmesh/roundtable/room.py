"""Local, same-user round tables. Seat names are labels, not authentication.

One short lock per table. The immutable seat posts are the sequence log, so
there is no counter or aggregate file to reconcile after a writer exits.
Only mark() advances the technical cursor. It conveys no opinion or vote.
"""
import json
import math
import os
from pathlib import Path
import re
import secrets
import stat
import time
from contextlib import contextmanager

from . import portable

_directory = portable.directory
_sync_directory = portable.sync_directory


_PHASES = ("discussion", "convergence", "closed")
THREAD_ID = re.compile(r"W-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
_NAME = re.compile(r"[A-Za-z0-9\u3400-\u9fff][A-Za-z0-9\u3400-\u9fff_.-]{0,39}")


def _seat(name):
    if not isinstance(name, str) or not _NAME.fullmatch(name) or name.endswith("."):
        raise ValueError("席位名需以中英文或数字开头，可含 . - _，最长 40 字，末尾不能是点。")
    return name


def _text(value, label, optional=False):
    if not isinstance(value, str) or "\0" in value or (not optional and not value.strip()):
        raise ValueError(label + "需为有效文本。")


def _save(path, obj, *, replace=False):
    """Publish a complete file. Only an existing seat cursor can be replaced."""
    with portable.temporary(path.parent) as (tmp, stream):
        stream.write((json.dumps(obj, ensure_ascii=False, allow_nan=False) + "\n").encode())
        stream.flush()
        os.fsync(stream.fileno())
        stream.close()
        portable.publish(tmp, path, replace=replace)
        _sync_directory(path.parent)


def _read(path):
    with portable.reader(path) as stream:
        return json.load(stream)


@contextmanager
def _locked(root, rid):
    if not isinstance(rid, str) or not re.fullmatch(r"RT-[0-9A-F]{8}", rid):
        raise ValueError("圆桌编号无效。")
    folder = _directory(_directory(Path(root)) / rid)
    with portable.exclusive(folder / ".lock"):
        yield folder


def _index(folder):
    """Check continuity using directory entries without opening any post."""
    seats, records = {}, {}
    for path in sorted(_directory(folder / "seats").iterdir()):
        if path.name == ".DS_Store":
            continue
        name = _seat(path.name)
        has_json = False
        with os.scandir(_directory(path)) as files:
            for entry in files:
                if not entry.name.endswith(".json"):
                    continue
                has_json = True
                if not entry.is_file(follow_symlinks=False):
                    raise ValueError("圆桌记录需为普通文件。")
                if entry.name == "cursor.json":
                    seats[name] = path
                elif entry.name[0] in "0123456789":
                    seq = int(entry.name[:-5])
                    if seq < 1 or seq in records or entry.name != f"{seq:08d}.json":
                        raise ValueError("发言文件序号无效或重复。")
                    records[seq] = name
        # An interrupted join may leave an empty directory.
        if has_json and name not in seats:
            raise ValueError("缺少席位游标，请核对圆桌文件。")
    if max(records, default=0) != len(records):
        raise ValueError("发言序号不连续，请核对圆桌文件。")
    return seats, records


def _load(folder, reader=None):
    try:
        return _load_records(folder, reader)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("圆桌记录缺少必要字段或格式有误，请核对圆桌文件。") from exc


def _has_minutes(folder):
    """Published minutes close the table even before its scheduled deadline."""
    try:
        info = (folder / "minutes.json").lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("圆桌记录需为普通文件。")
    return True


def _load_records(folder, reader=None):
    data = _read(folder / "table.json")
    if data["id"] != folder.name:
        raise ValueError("圆桌编号与目录不符。")
    paths, records = _index(folder)
    if data["host"] not in paths:
        raise ValueError("缺少主持人或发言序号不连续，请核对圆桌文件。")
    if reader is not None and reader not in paths:
        raise ValueError("请先使用该席位加入圆桌。")
    seats = {name: _read(path / "cursor.json") for name, path in paths.items()
             if reader is None or reader == name}
    for cursor in seats.values():
        if (type(cursor["through"]) is not int or not 0 <= cursor["through"] <= len(records)
                or cursor["phase"] not in _PHASES):
            raise ValueError("席位游标与发言记录不符，请核对圆桌文件。")
    posts = []
    start = seats[reader]["through"] if reader is not None else 0
    for seq in range(start + 1, len(records) + 1):
        name = records[seq]
        if reader == name:
            continue
        item = _read(paths[name] / f"{seq:08d}.json")
        if item["seat"] != name or type(item["seq"]) is not int or item["seq"] != seq:
            raise ValueError("发言的席位或序号与文件不符。")
        posts.append(item)
    data.update(seats=seats, posts=posts, summaries={}, conclusion="")
    if reader is not None:
        data["through"] = len(records)
        if _has_minutes(folder):
            data["conclusion"] = True
        return data
    try:
        minutes = _read(folder / "minutes.json")
    except FileNotFoundError:
        pass
    else:
        data.update(summaries=minutes["summaries"], conclusion=minutes["conclusion"])
    return data


def phase(data, now=None):
    if now is None:
        now = time.time()
    if data.get("conclusion") or now >= data["end_at"]:
        return "closed"
    return "convergence" if now >= data["converge_at"] else "discussion"


def _register(folder, name):
    directory = _directory(folder / "seats" / name, create=True)
    cursor = {"through": 0, "phase": "discussion"}
    _save(directory / "cursor.json", cursor)
    _sync_directory(directory.parent)
    return cursor


def create(root, *, topic, thread, host, interval, converge_at, end_at, rules, name=None):
    _seat(host)
    _text(topic, "议题")
    _text(rules, "议事规则", optional=True)
    if not isinstance(thread, str) or (thread and not THREAD_ID.fullmatch(thread)):
        raise ValueError("请提供 W- 开头的完整 Thread ID，或省略 --thread。")
    if type(interval) is not int or interval <= 0:
        raise ValueError("间隔需为正整数秒。")
    now = time.time()
    if (not all(type(t) in (int, float) and math.isfinite(t) for t in (converge_at, end_at))
            or not now < converge_at < end_at):
        raise ValueError("请设置未来的收束时间和更晚的截止时间。")
    root = _directory(Path(root), create=True)
    from .table_names import reserve
    with reserve(root, topic, name) as naming:
        return _create(root, dict(topic=topic, thread=thread, host=host, interval=interval,
                                  created_at=now, converge_at=converge_at, end_at=end_at,
                                  rules=rules, **naming))


def _create(root, header):
    while True:
        rid = "RT-" + secrets.token_hex(4).upper()
        try:
            (root / rid).mkdir(mode=0o700)
            break
        except FileExistsError:
            continue
    with _locked(root, rid) as folder:
        _register(folder, header["host"])
        _save(folder / "table.json", dict(id=rid, **header))
        _sync_directory(root)
        return _load(folder)


def snapshot(root, rid):
    with _locked(root, rid) as folder:
        return _load(folder)


def unread(root, rid, seat):
    """Read only this seat's cursor and others' unread posts. Never mark."""
    with _locked(root, rid) as folder:
        return _load(folder, _seat(seat))


def join(root, rid, seat):
    _seat(seat)
    with _locked(root, rid) as folder:
        data = _load(folder)
        if seat in data["seats"]:
            return data
        if phase(data) == "closed":
            raise ValueError("圆桌已截止，不能再加入。")
        if any(name.casefold() == seat.casefold() for name in data["seats"]):
            raise ValueError("席位名与现有席位仅大小写不同，请换名或使用原名。")
        data["seats"][seat] = _register(folder, seat)
        return data


def _cursor(data, seat):
    if _seat(seat) not in data["seats"]:
        raise ValueError("请先使用该席位加入圆桌。")
    return data["seats"][seat]


def post(root, rid, seat, text, key=None):
    _text(text, "发言")
    if key is not None:
        _text(key, "幂等键")
    with _locked(root, rid) as folder:
        data = _load(folder)
        _cursor(data, seat)
        if key is not None:
            for old in data["posts"]:
                if old["seat"] == seat and old.get("key") == key:
                    if old["text"] != text:
                        raise ValueError("该席位已用同一幂等键提交过不同内容。")
                    return old
        now = time.time()
        if phase(data, now) == "closed":
            raise ValueError("圆桌已截止，不能再发言。")
        seq = len(data["posts"]) + 1
        item = dict(seq=seq, seat=seat, text=text, at=now)
        if key is not None:
            item["key"] = key
        _save(folder / "seats" / seat / f"{seq:08d}.json", item)
        return item


def _advance(data, cursor, through, requested):
    if type(through) is not int or not 0 <= through <= len(data["posts"]):
        raise ValueError("游标需指向已经存在的序号或 0。")
    rank = _PHASES.index(requested)
    if rank > _PHASES.index(phase(data)):
        raise ValueError("不能提前处理未来阶段。")
    return {"through": max(cursor["through"], through),
            "phase": _PHASES[max(_PHASES.index(cursor["phase"]), rank)]}


def mark(root, rid, seat, through, phase):
    with _locked(root, rid) as folder:
        data = _load(folder)
        cursor = _cursor(data, seat)
        updated = _advance(data, cursor, through, phase)
        if updated != cursor:
            _save(folder / "seats" / seat / "cursor.json", updated, replace=True)
        return updated


def finalize(root, rid, seat, summaries, conclusion, allow_early=False):
    with _locked(root, rid) as folder:
        data = _load(folder)
        if seat != data["host"]:
            raise ValueError("只有主持人可以定稿。")
        if type(allow_early) is not bool:
            raise ValueError("提前定稿需明确指定 --early。")
        # A retry may follow a successful commit whose export was interrupted.
        # Apply the timing rule only to a new draft, under the same lock as post().
        if not data["conclusion"]:
            stage = phase(data)
            if allow_early and stage != "convergence":
                if stage == "closed":
                    raise ValueError("圆桌已截止，请使用普通 finish 定稿，去掉 --early。")
                raise ValueError("自由讨论阶段不能提前定稿，须等到收敛阶段。")
            if not allow_early and stage != "closed":
                raise ValueError("普通定稿须等到圆桌截止。收敛阶段经全员明确确认后可用 --early。")
        if not isinstance(summaries, dict) or set(summaries) != {str(p["seq"]) for p in data["posts"]}:
            raise ValueError("请按发言序号逐条提供纪要，不能漏项或多项。")
        for summary in summaries.values():
            _text(summary, "逐条纪要")
        _text(conclusion, "结论")
        if data["conclusion"]:
            if data["summaries"] != summaries or data["conclusion"] != conclusion:
                raise ValueError("已有不同内容的定稿，已保留原稿。")
            return data
        _save(folder / "minutes.json", dict(summaries=summaries, conclusion=conclusion))
        data.update(summaries=summaries, conclusion=conclusion)
        return data
