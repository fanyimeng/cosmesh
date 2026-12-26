"""Exercise local spoken names, pinned seats, and backups on isolated data."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile
import json
import time
import unittest

from cosmesh.roundtable import cli as rt, room, table_names as names
from tests.test_roundtable import call_cli


class Naming(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.start = time.time()

    def create(self, name="M31外盘"):
        now = time.time()
        return room.create(self.root, name=name, topic="讨论一下 M31 外盘，先看什么？",
                           host="Codex", thread="", interval=15, converge_at=now+30,
                           end_at=now+60, rules="头脑风暴")

    def cli(self, *args, **options):
        return call_cli(self.root, *args, **options)

    def test_speakable_fallback(self):
        opened = self.create(None)
        self.assertEqual(opened["name"],"M31外盘")
        self.assertEqual(self.cli("join","ｍ３１ 外盘","--seat","DSH")["id"],opened["id"])
        for illegal in ["../a","RT-0123ABCD","", "x/y"]:
            with self.assertRaises(ValueError):
                self.create(illegal)
        with self.assertRaises(ValueError):
            names.resolve(self.root,"M31")

    def test_active_collision_across_processes(self):
        def make(i):
            return self.cli("create","--name","FAST基线","--topic","基线","--seat",f"Host{i}",
                            "--converge-in","30m","--end-in","1h")
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(make,range(4)))
        self.assertEqual({r["name"] for r in rows},{"FAST基线","FAST基线-2","FAST基线-3","FAST基线-4"})
        for r in rows:
            self.assertIn(r["name"], r["invitation"])
            self.assertNotIn("SKILL.md", r["invitation"])
            self.assertEqual(names.resolve(self.root,r["name"]),r["id"])
        self.assertEqual(len(self.cli("list")),4)

    def test_cli_must_pin_original_table_after_join(self):
        with patch("time.time", return_value=self.start-180):
            old = self.create()
        new = self.cli("create", "--topic", "下一次", "--name", old["name"], "--seat", "Codex",
                       "--converge-in", "5m", "--end-in", "30m")
        self.assertEqual(new["previous"]["id"], old["id"])
        self.assertTrue(Path(new["previous"]["backup"]).is_file())
        self.assertEqual(self.cli("status", old["name"])["id"], new["id"])
        self.assertEqual(self.cli("join", old["id"], "--seat", "Codex")["id"], old["id"])
        for ref in (old["name"], old["id"]):
            self.cli("post", ref, "--seat", "Codex", "--body", "迟到的发言", success=False)
        self.assertEqual(self.cli("transcript", new["id"])["posts"], [])
        self.assertEqual([r["id"] for r in self.cli("list")], [new["id"]])

    def test_rename_backup_and_delayed_minutes(self):
        old = self.create()
        rid = old["id"]
        room.post(self.root,rid,"Codex","原来这桌的意见")
        with patch("time.time",return_value=self.start+90):
            new = self.create()
            self.assertNotEqual(new["id"],rid)
            archive = new["replaces"]
            self.assertRegex(archive["name"], r"^M31外盘-\d{8}-\d{6}$")
            self.assertEqual(names.resolve(self.root,archive["name"]),rid)
            self.assertEqual(names.resolve(self.root,"M31外盘"),new["id"])
            with ZipFile(self.root/archive["backup"]) as z:
                self.assertIsNone(z.testzip())
                entry = json.loads(z.read(rid+"/seats/Codex/00000001.json"))
                self.assertEqual(entry["text"],"原来这桌的意见")
            with self.assertRaises(ValueError):
                room.post(self.root,rid,"Codex","迟到的发言")
            room.finalize(self.root,rid,"Codex",{"1":"旧桌纪要"},"旧桌结束")
            self.assertEqual(room.snapshot(self.root,new["id"])["summaries"],{})
            self.assertTrue(rt.export(self.root,rid,"Codex")["finalized"])
            self.assertIn(archive["name"],(self.root/rid/"index.html").read_text(encoding="utf-8"))
        self.assertEqual(self.cli("status",rid)["name"],archive["name"])
        self.assertEqual(len(self.cli("list","--all")),2)

    def test_early_minutes_release_name_and_keep_original_deadline(self):
        old = self.create()
        rid = old["id"]
        header = self.root / rid / "table.json"
        original = header.read_bytes()
        room.join(self.root, rid, "DSH")
        with patch("time.time", return_value=old["converge_at"]):
            room.post(self.root, rid, "Codex", "各席还有补充吗？")
            room.post(self.root, rid, "DSH", "已确认，没有补充。")
            notes = {"1": "询问是否有补充", "2": "确认没有补充"}
            with self.assertRaises(ValueError):
                room.finalize(self.root, rid, "Codex", {"1": notes["1"]}, "结论", allow_early=True)
            self.assertEqual(names.listing(self.root)[0]["phase"], "convergence")
            completed = room.finalize(self.root, rid, "Codex", notes, "结论", allow_early=True)
            self.assertEqual(room.phase(completed), "closed")
            batch = rt.poll(self.root, rid, "Codex", block=True, timeout=1)
            self.assertEqual(batch["event"], "closed")
            self.assertEqual([p["seat"] for p in batch["posts"]], ["DSH"])
            for early in (True, False):
                self.assertEqual(room.finalize(self.root, rid, "Codex", notes, "结论",
                                               allow_early=early), completed)
            with self.assertRaises(ValueError):
                room.finalize(self.root, rid, "Codex", notes, "另一个结论", allow_early=True)
            with self.assertRaises(ValueError):
                room.finalize(self.root, rid, "DSH", notes, "结论", allow_early=True)
            with self.assertRaises(ValueError):
                room.post(self.root, rid, "DSH", "迟到的补充")
            with self.assertRaises(ValueError):
                room.join(self.root, rid, "Other")
        self.assertEqual(header.read_bytes(), original)
        self.assertEqual(self.cli("list"), [])
        row, = self.cli("list", "--all")
        self.assertEqual((row["id"], row["phase"], row["finalized"]), (rid, "closed", True))
        new = self.create()
        self.assertEqual(new["name"], old["name"])
        self.assertEqual(new["replaces"]["id"], rid)
        self.assertEqual(names.resolve(self.root, old["name"]), new["id"])
        self.assertEqual(names.resolve(self.root, new["replaces"]["name"]), rid)
        with ZipFile(self.root / new["replaces"]["backup"]) as archive:
            self.assertEqual(json.loads(archive.read(rid + "/minutes.json"))["summaries"], notes)

    def test_first_finish_requires_the_correct_phase_even_at_deadline(self):
        item = self.create()
        rid = item["id"]
        for when, early in ((item["converge_at"] - .01, True),
                            (item["converge_at"], False),
                            (item["end_at"], True)):
            with self.subTest(when=when), patch("time.time", return_value=when):
                with self.assertRaises(ValueError):
                    room.finalize(self.root, rid, "Codex", {}, "结论", allow_early=early)
                self.assertFalse((self.root / rid / "minutes.json").exists())
        with patch("time.time", return_value=item["end_at"]):
            done = room.finalize(self.root, rid, "Codex", {}, "结论")
            self.assertEqual(done["conclusion"], "结论")

    def test_final_backup(self):
        rid = self.create()["id"]
        with patch("time.time", return_value=self.start+90):
            room.finalize(self.root,rid,"Codex",{},"记录")
            rt.export(self.root,rid,"Codex")
            new = self.create()
            with ZipFile(self.root/new["replaces"]["backup"]) as z:
                for f in ("ROUNDTABLE.md","minutes.json","index.html","table.json"):
                    self.assertEqual(z.read(rid+"/"+f), (self.root/rid/f).read_bytes())

    def test_backup_failure_keeps_mapping(self):
        rid = self.create()["id"]
        with patch("time.time",return_value=self.start+90),patch.object(
                names, "_backup", side_effect=OSError("full disk")):
            with self.assertRaises(OSError):
                self.create()
        self.assertEqual(names.resolve(self.root,"M31外盘"),rid)
        self.assertEqual(len(names.listing(self.root)),1)

    def test_earlier_pilot_without_name(self):
        rid = self.create()["id"]
        path = self.root/rid/"table.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["name"]
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.cli("status",rid)["id"],rid)
        self.assertEqual(self.cli("list")[0]["name"],rid)
