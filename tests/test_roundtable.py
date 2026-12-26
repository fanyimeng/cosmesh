"""Isolated Round Table storage, polling, CLI and offline reports."""
from concurrent.futures import ThreadPoolExecutor
from html import escape
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from cosmesh.roundtable import cli as rt, room, render


def call_cli(root, *args, success=True, machine=True, stdin=None):
    """Run the active interpreter's package with synthetic local paths only."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("COSMESH_")}
    env.update(HOME=str(root), USERPROFILE=str(root), COSMESH_DATA_DIR=str(root / "unused-data"),
               COSMESH_PROFILE_DIR=str(root / "unused-profile"), PYTHONUTF8="1")
    argv = [sys.executable, "-B", "-m", "cosmesh", "roundtable", "--root", str(root), *args]
    if machine:
        argv.append("--json")
    proc = subprocess.run(argv, capture_output=True, encoding="utf-8", input=stdin, env=env, timeout=30)
    if success != (proc.returncode == 0):
        raise AssertionError((args, proc.returncode, proc.stdout, proc.stderr))
    result = json.loads(proc.stdout)
    if result["ok"] is not success:
        raise AssertionError(result)
    if success:
        return result["data"]
    if result["data"] is not None or not result["error"]["code"] or not result["error"]["message"]:
        raise AssertionError(result)
    return result["error"]


class TestTable(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.start = time.time()
        self.data = room.create(self.root, topic="自由讨论", thread="", host="A", interval=300,
                                converge_at=self.start+377, end_at=self.start+451, rules=rt.RULES)
        self.rid = self.data["id"]
        room.join(self.root, self.rid, "B")

    def post(self, seat="A", text="新想法", key=None):
        return room.post(self.root, self.rid, seat, text, key)

    def poll(self, seat="B"):
        return rt.poll(self.root, self.rid, seat)

    def test_separate_posts_and_idempotency(self):
        one = self.post(key="first")
        self.assertEqual(one, self.post(key="first"))
        with self.assertRaises(ValueError):
            self.post(text="另一条", key="first")
        self.post("B", key="first")
        for i, seat in enumerate(["A","B"],1):
            self.assertTrue((self.root/self.rid/"seats"/seat/f"{i:08d}.json").exists())
        with self.assertRaises(ValueError):
            self.post("unknown")
        with self.assertRaises(ValueError):
            room.join(self.root, self.rid, "../outside")

    def test_race_and_own_posts(self):
        self.post("A", "一")
        read = self.poll()
        self.post("A", "二")
        self.post("B", "我的意见")
        room.mark(self.root, self.rid, "B", read["through"], read["phase"])
        room.join(self.root, self.rid, "B")
        again = self.poll()
        self.assertEqual([p["text"] for p in again["posts"]], ["二"])
        self.assertEqual(again["through"], 3)
        room.mark(self.root, self.rid, "B", 3, "discussion")
        room.mark(self.root, self.rid, "A", 3, "discussion")
        self.assertEqual(self.poll()["event"], "idle")
        self.assertEqual(self.poll()["phase"], "discussion")
        with self.assertRaises(ValueError):
            room.mark(self.root, self.rid, "B", 4, "discussion")
        with self.assertRaises(ValueError):
            room.mark(self.root, self.rid, "B", 3, "closed")

    def test_empty_poll_opens_no_post(self):
        self.post("A")
        room.mark(self.root, self.rid, "B", 1, "discussion")
        with patch.object(room,"_read",wraps=room._read) as files:
            self.poll()
        self.assertEqual([c.args[0].name for c in files.call_args_list], ["table.json","cursor.json"])

    def test_two_times_no_new_messages(self):
        now = [self.start+309]
        def sleep(t):
            now[0] += t
        with patch("time.time",side_effect=lambda: now[0]),patch("time.sleep",side_effect=sleep):
            one = rt.poll(self.root, self.rid, "A", True)
            self.assertEqual((one["event"],one["phase"]), ("phase","convergence"))
            self.assertEqual(now[0], self.start+377)
            room.mark(self.root, self.rid, "A", one["through"], one["phase"])
            two = rt.poll(self.root, self.rid, "A", True)
            self.assertEqual(two["event"], "closed")
            self.assertEqual(now[0], self.start+451)
            with self.assertRaises(ValueError):
                self.post()

    def test_timeout(self):
        result = rt.poll(self.root, self.rid, "A", True, .03)
        self.assertEqual(result["event"], "timeout")
        self.assertEqual(self.poll("A")["event"], "idle")

    def test_concurrent_retries(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(lambda i:self.post("AB"[i%2],str(i),str(i)), list(range(12))*2))
        self.assertEqual(rows[:12], rows[12:])
        self.assertEqual(sorted(set(x["seq"] for x in rows)), list(range(1,13)))

    def test_only_host_can_finalize_every_post(self):
        original = "第一段\n\n下一段 & 证据 <script>alert(1)</script>"
        self.post("B",original)
        def finish(seat, notes):
            return room.finalize(self.root, self.rid, seat, notes, "保留这个想法。")
        notes = {"1":"首条纪要"}
        with self.assertRaises(ValueError):
            finish("A", notes)
        with self.assertRaises(ValueError):
            rt.export(self.root,self.rid,"B")
        draft = rt.export(self.root,self.rid,"A")
        self.assertFalse(draft["finalized"])
        self.assertNotIn("首条纪要", Path(draft["html"]).read_text(encoding="utf-8"))
        with patch("time.time",return_value=self.start+500):
            for seat, wrong in [("B",notes),("A",{}),("A",{"1":" "})]:
                with self.assertRaises(ValueError):
                    finish(seat, wrong)
            finish("A",notes)
            finish("A",notes)
            with self.assertRaises(ValueError):
                finish("A",{"1":"替换"})
        out = rt.export(self.root,self.rid,"A")
        page = Path(out["html"]).read_text(encoding="utf-8")
        self.assertIn(escape(original), page)
        self.assertNotIn(original, page)
        self.assertIn(original, Path(out["document"]).read_text(encoding="utf-8"))
        self.assertIn("首条纪要",page)

    def test_private_source_read(self):
        tid = "W-00112233-4455-4677-8899-aabbccddeeff"
        packet = dict(thread=tid, goal="demo", latest_summary=None, recent=[])
        with patch("cosmesh.threads.Workbench") as workbench, \
                patch("cosmesh.thread_lifecycle.continuation") as handoff:
            handoff.return_value = dict(packet, local_locations=["private"])
            self.assertEqual(rt.read_source(dict(thread=tid)), packet)
            handoff.assert_called_once_with(workbench.return_value, tid, ready=True, fresh=False)
            workbench.return_value.append.assert_not_called()
            handoff.return_value = dict(packet, thread="W-other")
            with self.assertRaises(ValueError):
                rt.read_source(dict(thread=tid))

    def test_cli_template_raw_and_wrapped(self):
        with patch("time.time", return_value=self.start - 600):
            rid = room.create(self.root, topic="过去的讨论", thread="", host="A", interval=30,
                              converge_at=self.start-300, end_at=self.start-90, rules=rt.RULES)["id"]
            room.post(self.root, rid, "A", "原始发言")
        minutes = call_cli(self.root, "template", rid, "--seat", "A", machine=False)
        self.assertEqual(minutes, {"summaries":{"1":""}, "conclusion":""})
        finish = ("finish", rid, "--seat", "A", "--file", "-")
        call_cli(self.root, *finish, stdin=json.dumps(minutes), success=False)
        minutes["summaries"]["1"] = "这条发言的概述"
        minutes["conclusion"] = "主持人的结论"
        for body in ({"ok": True, "data": minutes}, minutes):
            report = call_cli(self.root, *finish, stdin=json.dumps(body))
            self.assertTrue(report["finalized"])
            self.assertEqual(report["summaries"], 1)
            document = Path(report["document"]).read_text(encoding="utf-8")
            for item in ("原始发言", "这条发言的概述", "主持人的结论"):
                self.assertIn(item, document)
        self.assertFalse((self.root / "unused-data").exists())

    def test_demo_and_color_contrast(self):
        for i in range(7):
            text = ("https://doi.org/10.1086/662219" if i == 0 else
                    "https://doi.org/10.1088/0004-6256/136/6/2563" if i == 1 else f"第 {i+1} 条发言")
            self.post("AB"[i % 2], text)
        page = render.render_html(room.snapshot(self.root, self.rid))
        self.assertIn('class="count">7 条',page)
        self.assertEqual(page.count('<article '),7)
        self.assertEqual(page.count('<a href="https://doi.org/'),2)
        for hexcolor in render._COLORS:
            rgb = [int(hexcolor[i:i+2],16)/255 for i in (1,3,5)]
            lum = sum(w*(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4)
                      for w,v in zip((.2126,.7152,.0722),rgb))
            self.assertGreaterEqual(1.05/(lum+.05),4.5)

    def test_cli_modes(self):
        def cli(*args):
            return call_cli(self.root, *args)
        opened = cli("create","--seat","主持","--topic","短测试","--interval","1s",
                     "--converge-in","5m","--end-in","8m")
        rid = opened["id"]
        cli("join",rid,"--seat","乙")
        self.assertEqual(cli("check",rid,"--seat","乙")["event"],"idle")
        with ThreadPoolExecutor(max_workers=1) as worker:
            pending = worker.submit(cli,"wait",rid,"--seat","乙","--timeout","12s")
            time.sleep(.2)
            cli("post",rid,"--seat","主持","--body","话题甲")
            self.assertEqual(pending.result(timeout=20)["posts"][0]["text"],"话题甲")


if __name__ == "__main__":
    unittest.main()
