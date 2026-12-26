"""Memorable local names for immutable round-table IDs."""
from contextlib import contextmanager
from datetime import datetime
import os
from pathlib import Path
import re
import unicodedata
import zipfile

from . import portable


ID = re.compile(r"RT-[0-9A-F]{8}")


def key(text):
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def short_name(topic, name=None):
    """The moderator normally provides a topic-specific name via --name."""
    if name is None:
        text = unicodedata.normalize("NFKC", topic).strip()
        text = re.sub(r"^(?:(?:请|我们|一起|关于|针对|来|讨论一下|讨论|一下|研究|如何|怎样|分析|评估)\s*)+", "", text)
        text = re.split(r"[，,。？！?!：:；;\n]", text, 1)[0]
        name = re.sub(r"[^\w\u3400-\u9fff]+", "", text).strip("_")[:16] or "圆桌"
    name = " ".join(unicodedata.normalize("NFKC", name).split())
    if (not re.fullmatch(r"[\w\u3400-\u9fff][\w\u3400-\u9fff .+\-]{0,39}", name)
            or name.endswith(".") or ID.fullmatch(key(name).upper())):
        raise ValueError("请用 1–40 个字的易读桌名，避免路径符号和 RT 编号。")
    return name


@contextmanager
def _registry(root):
    from .room import _directory
    folder = _directory(Path(root))
    with portable.exclusive(folder / ".names.lock"):
        yield folder


def _rows(root):
    from .room import _read, _directory, _has_minutes, phase
    rows, archived = {}, {}
    for path in root.iterdir():
        if not ID.fullmatch(path.name):
            continue
        try:
            header = _read(_directory(path) / "table.json")
        except FileNotFoundError:
            continue  # a create interrupted before its final commit
        if header["id"] != path.name:
            raise ValueError("圆桌目录与编号不符。")
        rid = header["id"]
        finalized = _has_minutes(path)
        rows[rid] = dict(id=rid, name=header.get("name",rid), topic=header["topic"],
                         host=header["host"], end_at=header["end_at"],
                         phase="closed" if finalized else phase(header), finalized=finalized,
                         archived=False)
        old = header.get("replaces")
        if old:
            archived[old["id"]] = old
    for rid, old in archived.items():
        if rid in rows:
            rows[rid].update(archived=True, name=old["name"], backup=old["backup"])
    return sorted(rows.values(), key=lambda r: (r["archived"], -r["end_at"], r["name"]))


def listing(root):
    if not Path(root).exists():
        return []
    with _registry(root) as folder:
        return _rows(folder)


def resolve(root, text):
    if ID.fullmatch(text.upper()):
        return text.upper()
    matches = [r["id"] for r in listing(root) if key(r["name"]) == key(text)]
    if len(matches) != 1:
        raise ValueError("没有唯一匹配的圆桌，请用 list --all 核对桌名。")
    return matches[0]


def _backup(folder, old, alias):
    """Snapshot only the known room files. Never follow links or move the source."""
    from .room import _directory, _index, _locked, _sync_directory
    archives = _directory(folder / "archives", create=True)
    rid = old["id"]
    dest = archives / f"{alias}-{rid}.zip"
    with _locked(folder, rid) as table:
        seats, records = _index(table)
        files = [table/"table.json", *(p/"cursor.json" for p in seats.values())]
        files.extend(seats[seat]/f"{seq:08d}.json" for seq,seat in sorted(records.items()))
        files.extend(table/p for p in ("minutes.json","ROUNDTABLE.md","index.html") if (table/p).exists())
        with portable.temporary(archives) as (tmp, temp):
            with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as z:
                for path in files:
                    portable.archive_file(z, path, folder)
            temp.flush()
            os.fsync(temp.fileno())
            with zipfile.ZipFile(temp) as z:
                if z.testzip() is not None:
                    raise ValueError("旧桌备份校验失败。")
            temp.close()
            # An interrupted earlier attempt may have saved a valid backup.
            for i in range(1, 10000):
                target = dest if i == 1 else dest.with_name(f"{dest.stem}-{i}.zip")
                try:
                    portable.publish(tmp, target)
                    break
                except FileExistsError:
                    continue
            else:
                raise ValueError("同名备份过多。")
        _sync_directory(archives)
    return dict(id=rid, name=alias, backup=str(target.relative_to(folder)))


def _unused(base, used):
    candidate = base
    suffix = 2
    while key(candidate) in used:
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


@contextmanager
def reserve(root, topic, requested):
    """The new table header publishes the new name and dated historical alias together."""
    desired = short_name(topic, requested)
    with _registry(root) as folder:
        rows = _rows(folder)
        used = {key(r["name"]):r for r in rows}
        old = used.get(key(desired))
        if not old:
            yield dict(name=desired)
        elif old["phase"] != "closed" or old["archived"]:
            yield dict(name=_unused(desired, used))
        else:
            date = datetime.fromtimestamp(old["end_at"]).strftime("%Y%m%d-%H%M%S")
            alias = _unused(old["name"] + "-" + date, used)
            yield dict(name=desired, replaces=_backup(folder, old, alias))
