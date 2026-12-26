"""Isolated Round Table storage, polling, CLI and offline reports."""
from concurrent.futures import ThreadPoolExecutor
from base64 import b64decode, b64encode
from html import escape
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from cosmesh.roundtable import cli as rt, room, render


PNG = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")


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

    def test_opening_guides_participants_without_restricting_dissent(self):
        opened = call_cli(self.root, "create", "--topic", "如何区分两种解释？",
                          "--seat", "主持", "--converge-in", "10m", "--end-in", "20m")
        rid = opened["id"]
        opening = call_cli(self.root, "post", rid, "--seat", "主持", "--body", "先看观测差异。")
        joined = call_cli(self.root, "join", rid, "--seat", "乙")
        self.assertEqual(joined["rules"], opened["rules"])
        for phrase in ("开场白", "发言前", "宗旨和精神", "不同意见", "偏题", "artifacts/",
                       "finish --early", "收敛阶段", "明确确认", "沉默"):
            self.assertIn(phrase, joined["rules"])
        self.assertEqual(rt.poll(self.root, rid, "乙")["posts"], [opening])
        reply = call_cli(self.root, "post", rid, "--seat", "乙", "--body", "我质疑这两个前提。")
        self.assertEqual(rt.poll(self.root, rid, "主持")["posts"], [reply])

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
        for paragraph in original.split("\n\n"):
            self.assertIn("<p>" + escape(paragraph) + "</p>", page)
        self.assertNotIn("<script>alert(1)</script>", page)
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

    def test_cli_early_finish_and_closed_poll(self):
        # Real subprocesses check the phase using the persisted timestamps.
        finish = ("finish", self.rid, "--seat", "A", "--file", "-")
        raw = json.dumps(dict(summaries={}, conclusion="done"))
        error = call_cli(self.root, *finish, "--early", stdin=raw, success=False)
        self.assertIn("自由讨论", error["message"])
        self.assertFalse((self.root / self.rid / "minutes.json").exists())
        with patch("time.time", return_value=self.start - 500):
            rid = room.create(self.root, topic="收尾", thread="", host="A", interval=30,
                              converge_at=self.start-100, end_at=self.start+500, rules=rt.RULES)["id"]
        room.join(self.root, rid, "B")
        room.post(self.root, rid, "A", "各席还有补充吗？")
        room.post(self.root, rid, "B", "没有补充，保留前面的不同意见。")
        header = (self.root / rid / "table.json").read_bytes()
        raw = json.dumps(dict(summaries={"1": "询问全员", "2": "没有补充"}, conclusion="保留分歧"))
        for seat, flags in (("A", []), ("B", ["--early"]), ("A", ["--ear"])):
            call_cli(self.root, "finish", rid, "--seat", seat, "--file", "-", *flags,
                     stdin=raw, success=False)
            self.assertFalse((self.root / rid / "minutes.json").exists())
        args = ("finish", rid, "--seat", "A", "--file", "-", "--early")
        report = call_cli(self.root, *args, stdin=raw)
        self.assertTrue(report["finalized"])
        self.assertIn("已定稿", Path(report["html"]).read_text(encoding="utf-8"))
        self.assertEqual((self.root / rid / "table.json").read_bytes(), header)
        self.assertEqual(call_cli(self.root, "status", rid)["phase"], "closed")
        check = call_cli(self.root, "wait", rid, "--seat", "B", "--timeout", "5s")
        self.assertEqual((check["event"], check["next_check_in"]), ("closed", 0))
        call_cli(self.root, "post", rid, "--seat", "A", "--body", "再补充", success=False)
        self.assertEqual(call_cli(self.root, *args, stdin=raw), report)

    def test_figures_in_posts_summaries_and_conclusion_preserve_sources(self):
        folder = self.root / self.rid
        image = folder / "artifacts" / "A" / "曲线 (1).PNG"
        image.parent.mkdir(parents=True)
        image.write_bytes(PNG)
        caption = '亮度 "1" <img onerror=x> & 温度'
        post = f"测量前\n![{caption}](artifacts/A/{image.name})\n测量后"
        summary = f"A：![概述]({image})"
        conclusion = f"![结论]({image.as_uri()})"
        self.post(text=post)
        with patch("time.time", return_value=self.data["converge_at"]):
            room.finalize(self.root, self.rid, "A", {"1": summary}, conclusion, allow_early=True)
        minutes = (folder / "minutes.json").read_bytes()
        output = rt.export(self.root, self.rid, "A")
        page = Path(output["html"]).read_text(encoding="utf-8")
        self.assertIn("default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                      "img-src data:; base-uri 'none'; form-action 'none'", page)
        self.assertEqual(page.count('<figure class="md-fig"><img src="data:image/png;base64,' +
                                    b64encode(PNG).decode() + '"'), 3)
        self.assertIn(f'alt="{escape(caption)}" loading="lazy"><figcaption>{escape(caption)}</figcaption>', page)
        self.assertNotIn("<img onerror", page)
        self.assertNotIn("<p><figure", page)
        self.assertNotIn(str(folder), page)
        self.assertNotIn("A：", page)
        self.assertEqual(minutes, (folder / "minutes.json").read_bytes())
        document = Path(output["document"]).read_text(encoding="utf-8")
        for raw in (post, summary, conclusion):
            self.assertIn(raw, document)
        image.unlink()
        self.assertIn("data:image/png", Path(output["html"]).read_text(encoding="utf-8"))
        rt.export(self.root, self.rid, "A")
        self.assertNotIn("<img ", Path(output["html"]).read_text(encoding="utf-8"))

    def test_demo_and_color_contrast(self):
        for i in range(7):
            text = ("https://doi.org/10.1086/662219" if i == 0 else
                    "https://doi.org/10.1088/0004-6256/136/6/2563" if i == 1 else f"第 {i+1} 条发言")
            self.post("AB"[i % 2], text)
        page = render.render_html(room.snapshot(self.root, self.rid))
        self.assertIn('class="count">7 条',page)
        self.assertEqual(page.count('<article '),7)
        self.assertEqual(page.count('<a href="https://doi.org/'),2)
        self.assertEqual(len(set(render._COLORS)), 8)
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

    def test_display_only_speaker_cleanup_and_offline_controls(self):
        self.post("B", "B：原文保留 $x$。")
        self.post("A", "主持回复")
        self.post("B", "保留其他发言者姓名")
        summaries = {"1": "B：**先校准** $x$。", "2": "A 核对，然后 A 复查。", "3": "A 提出的补测可行。"}
        with patch("time.time", return_value=self.start + 500):
            room.finalize(self.root, self.rid, "A", summaries, "### 结论\n\n继续测量 $x$。")
        minutes = self.root / self.rid / "minutes.json"
        before = minutes.read_bytes()
        report = rt.export(self.root, self.rid, "A")
        page = Path(report["html"]).read_text(encoding="utf-8")
        self.assertEqual(minutes.read_bytes(), before)
        document = Path(report["document"]).read_text(encoding="utf-8")
        for value in summaries.values():
            self.assertIn(value, document)
        self.assertIn("B：原文保留", page)
        self.assertIn("<p><strong>先校准</strong> <math", page)
        self.assertIn("<p>核对，然后 A 复查。</p>", page)
        self.assertIn("<p>A 提出的补测可行。</p>", page)
        self.assertIn('<section class="conclusion"><h2>最终结论</h2><div class="body md"', page)
        self.assertIn("<h3>结论</h3>", page)
        self.assertEqual(page.count('class="body md summary"'), 3)
        self.assertEqual(page.count('class="body md original" dir="auto" hidden'), 3)
        self.assertEqual(page.count("会后概述"), 3)
        self.assertNotIn("会后撰写", page)
        self.assertEqual(page.count("<math "), 3)

    def test_dark_default_theme_and_draft_without_minutes(self):
        self.post("A", "这是一个草稿。")
        data = room.snapshot(self.root, self.rid)
        page = render.render_html(dict(data, demo=True))
        self.assertIn('<html lang="zh-CN" data-theme="dark">', page)
        self.assertIn('class="badge">示例', page)
        self.assertEqual(page.count('id="theme-toggle"'), 1)
        self.assertIn('data-theme="light"', page)
        self.assertIn('border-left:5px solid', page)
        self.assertIn('localStorage.getItem', page)
        self.assertIn('localStorage.setItem', page)
        self.assertIn('default-src \'none\'', page)
        self.assertNotIn("<script src", page)
        self.assertIn('<noscript><style>.choices,.summary,.theme-toggle{display:none}', page)
        self.assertIn('.original[hidden]{display:block}', page)
        self.assertIn('@media print', page)
        self.assertIn('disabled title="暂无概述"', page)
        self.assertNotIn('class="body md summary"', page)
        self.assertNotIn('class="body md original" dir="auto" hidden', page)
        self.assertIn("Markdown", rt.RULES)
        self.assertIn("LaTeX", rt.RULES)
        self.assertIn("席位名", rt.RULES)

    def test_malformed_formulas_cannot_interrupt_finish(self):
        self.post("A", r"$$\frac{<script>}{a$$")
        self.post("B", r"正常的一条 $x^2$。")
        with patch("time.time", return_value=self.start + 500):
            room.finalize(self.root, self.rid, "A", {"1": r"$\unsupported{a}$", "2": "正常"},
                          r"\[\left(1\]")
        report = rt.export(self.root, self.rid, "A")
        page = Path(report["html"]).read_text(encoding="utf-8")
        self.assertIn(r"<code>\frac{&lt;script&gt;}{a</code>", page)
        self.assertIn(r"<code>\unsupported{a}</code>", page)
        self.assertIn(r"<code>\left(1</code>", page)
        self.assertIn("<msup>", page)
        self.assertEqual(page.count("<script>"), 1)


class TestFigures(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.art = self.root / "RT-12345678" / "artifacts"
        self.art.mkdir(parents=True)
        self.png = self.art / "a.png"
        self.png.write_bytes(PNG)

    def render(self, text):
        return render.render_markdown(text, artifacts_dir=self.art)

    def rejected(self, target):
        raw = f'![<拒绝>**原文**]({target})'
        self.assertEqual(self.render(raw), f'<p>{escape(raw)}</p>')

    def test_formats_boundaries_and_protected_text(self):
        for name, kind, data in (("a.png", "png", PNG), ("b.jpg", "jpeg", b"\xff\xd8\xff\xe0"),
                                 ("b.JPEG", "jpeg", b"\xff\xd8\xff\xdb"),
                                 ("c.webp", "webp", b"RIFF\x04\x00\x00\x00WEBP")):
            (self.art / name).write_bytes(data)
            self.assertIn(f'data:image/{kind};base64,{b64encode(data).decode()}',
                          self.render(f"![图](artifacts/{name})"))
        token = "![**图**](artifacts/a.png)"
        for source in (f"`{token}`", f"~~~\n{token}\n~~~", f"[{token}](#safe)", "$" + token + "$"):
            self.assertNotIn("<img ", self.render(source))
        self.assertNotIn("<img ", render.render_markdown(token))
        self.assertEqual(self.render(f"> - {token}\n\n|图|\n|---|\n|{token}|").count("<figure "), 2)
        self.png.write_bytes(PNG.ljust(2 * 1024 * 1024, b"\0"))
        self.assertIn("<figure ", self.render(token))
        with self.png.open("ab") as stream:
            stream.write(b"x")
        self.rejected("artifacts/a.png")

    def test_foreign_paths_urls_fake_images_and_nonfiles_are_literal(self):
        other = self.root / "RT-00000000" / "artifacts" / "b.png"
        other.parent.mkdir(parents=True)
        other.write_bytes(PNG)
        (self.art / "svg.png").write_bytes(b'<svg onload="bad()"></svg>')
        (self.art / "blob.svg").write_bytes(PNG)
        (self.art / "wrong.jpg").write_bytes(PNG)
        (self.art / "dir.png").mkdir()
        for target in (str(other), other.as_uri(), "artifacts/../../RT-00000000/artifacts/b.png",
                       "artifacts/../artifacts/a.png", "artifacts/%2e%2e/artifacts/a.png",
                       "artifacts/%00.png", "artifacts/svg.png", "artifacts/blob.svg",
                       "artifacts/wrong.jpg", "artifacts/dir.png", "artifacts/no.png", "a.png",
                       "https://doi.org/10.1234/f.png", "http://example.org/x.png", "file://example.org/a.png",
                       "data:image/png;base64,AAAA", "//example.org/a.png", "javascript:alert(1)"):
            with self.subTest(target=target):
                self.rejected(target)

    @unittest.skipIf(os.name == "nt", "Requires POSIX links and FIFO")
    def test_rejects_links_at_every_level_and_fifo(self):
        (self.art / "link.png").symlink_to(self.png)
        (self.art / "sub").symlink_to(self.art, target_is_directory=True)
        os.mkfifo(self.art / "pipe.png")
        for name in ("link.png", "sub/a.png", "pipe.png"):
            self.rejected("artifacts/" + name)
        os.link(self.png, self.art / "hard.png")
        self.rejected("artifacts/hard.png")
        (self.art / "hard.png").unlink()
        moved = self.art.rename(self.art.with_name("original"))
        self.art.symlink_to(moved, target_is_directory=True)
        self.rejected("artifacts/a.png")


class TestMarkdown(unittest.TestCase):
    def test_headings_lists_quotes_and_breaks(self):
        html = render.render_markdown(
            "# 要点\n1. 第一层\n   - 第二层\n     + 第三层\n       * 第四层\n2. 另一项\n"
            "\n> 引用\n> • 子项\n\n---\n\n#### 小结\n第一行\n第二行\n\n下一段")
        self.assertIn("<h3>要点</h3>", html)
        self.assertIn("<h4>小结</h4>", html)
        self.assertNotRegex(html, r"<h[12]>")
        self.assertEqual(html.count("<ul>"), 4)
        self.assertIn("<ol><li>第一层", html)
        self.assertIn("<li>第四层</li></ul></li></ul></li></ul></li>", html)
        self.assertIn("<blockquote><p>引用</p>", html)
        self.assertIn("<hr>", html)
        self.assertIn("<p>第一行<br>第二行</p>", html)
        self.assertIn("<p>下一段</p>", html)

    def test_table_alignment_and_protected_pipes(self):
        html = render.render_markdown(
            "|量|取值|说明|\n|:---|:---:|---:|\n" + r"| $|x|$ | `a|b` | A\|B |")
        self.assertEqual(html.count("<td"), 3)
        for align in ("left", "center", "right"):
            self.assertIn(f'<th style="text-align:{align}">', html)
        self.assertIn("<mo>|</mo>", html)
        self.assertIn("<code>a|b</code>", html)
        self.assertIn("A|B</td>", html)

    def test_chinese_emphasis_and_identifiers(self):
        html = render.render_markdown(
            "更正为**「在匹配算子上……」**。——**第一层（纯 CPU）**严格。"
            "**含 `x` 和 $y$**，*斜体*，~~撤回~~，*_P18_E1.json、raw_ltx_K 和 *.fits")
        for text in ("「在匹配算子上……」", "第一层（纯 CPU）"):
            self.assertIn(f"<strong>{text}</strong>", html)
        self.assertIn("<strong>含 <code>x</code> 和 <math", html)
        self.assertIn("<em>斜体</em>", html)
        self.assertIn("<del>撤回</del>", html)
        self.assertIn("*_P18_E1.json、raw_ltx_K 和 *.fits", html)
        variables = "σ_D 与 z_{1−β}，另见 ε_W 和 ΔA_emp"
        self.assertEqual(render.render_markdown(variables), f"<p>{variables}</p>")

    def test_fences_and_inline_code_are_opaque(self):
        raw = "**文字** <b> $x$ $$y$$ https://doi.org/10.1234/a"
        src = f"```python\n{raw}\n```\n~~~\n{raw}\n~~~\n`{raw}` 和 ``a`b``"
        html = render.render_markdown(src)
        self.assertEqual(html.count(escape(raw)), 3)
        self.assertEqual(html.count("<pre>"), 2)
        self.assertIn("<code>a`b</code>", html)
        for tag in ("<b>", "<strong>", "<math", "<a "):
            self.assertNotIn(tag, html)
        self.assertNotIn("<math", render.render_markdown("裸文本 C(L)，`C(P)`，ΔA。"))

    def test_links_are_escaped_and_never_reparsed(self):
        html = render.render_markdown(
            "[**说明**](https://example.org/a_(b)?x=1&y=2) [文件](file:///tmp/a.txt) "
            "[本页](#post-2) [页面](http://example.org) [https://doi.org/10.1234/x](#note) "
            "DOI 10.1234/k.2, https://arxiv.org/abs/1234.56789. "
            "https://ui.adsabs.harvard.edu/abs/2026A%26A...123A...1X/abstract。")
        self.assertEqual(html.count("<a "), 8)
        self.assertEqual(html.count('target="_blank" rel="noopener noreferrer"'), 6)
        self.assertIn('href="https://example.org/a_(b)?x=1&amp;y=2"', html)
        self.assertIn("<strong>说明</strong></a>", html)
        self.assertIn('href="https://doi.org/10.1234/k.2"', html)
        self.assertIn('href="https://arxiv.org/abs/1234.56789"', html)
        self.assertIn('href="#note">https://doi.org/10.1234/x</a>', html)

    def test_unsafe_links_and_html_only_render_text(self):
        for url in ("javascript:alert(1)", "JaVaScRiPt:alert(1)", "data:text/html,<svg/onload=1>",
                    "vbscript:x", "//example.org", "/absolute", "javascript&#58;x", "java\tscript:x",
                    'https://example.org/"onload="bad', "https://[broken"):
            with self.subTest(url=url):
                src = f"[查看]({url})"
                out = render.render_markdown(src)
                self.assertNotIn("<a ", out)
                self.assertIn(escape(src), out)
        html = render.render_markdown('<img src=x onerror="1">\n\n<script>alert(1)</script>')
        self.assertNotIn("<img", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)

    def test_standard_math_delimiters_and_mathml(self):
        src = (r"观测 $\hat{x}_i^2$ 与 \(\frac{\sqrt[3]{\alpha}}{1+\Delta}\)。" + "\n\n"
               r"$$\sum_{i=1}^n \mathbf{x}_i\in\mathbb{R}$$" + "\n"
               "\\[\n" + r"\min_{x}\left(\mathrm{MSE}+\operatorname{log}(x)\right)\,\text{two words}" + "\n\\]")
        html = render.render_markdown(src)
        self.assertEqual(html.count('<div class="math-block">'), 2)
        self.assertEqual(html.count('display="inline"'), 2)
        self.assertEqual(html.count('display="block"'), 2)
        self.assertNotIn('<p><div class="math-block">', html)
        self.assertEqual(html.count('<math xmlns="http://www.w3.org/1998/Math/MathML"'), 4)
        for xml in re.findall(r"<math .*?</math>", html, re.S):
            ET.fromstring(xml)
        for token in ("<msubsup>", "<mover", "<mroot>", "<mfrac>", "<munderover>",
                      "<munder>", "α", "Δ", 'stretchy="true"', 'mathvariant="bold"', "ℝ",
                      "<mtext>two words</mtext>", "<mspace"):
            self.assertIn(token, html)

    def test_currency_escaping_and_unbalanced_input(self):
        html = render.render_markdown(r"预算 $100，另需 $20，字面 \$5，$x$。未闭合 $y")
        self.assertEqual(html.count("<math "), 1)
        self.assertIn("预算 $100，另需 $20，字面 $5", html)
        self.assertIn("未闭合 $y", html)
        self.assertNotIn("<math ", render.render_markdown(r"$ x$ 和 $x $，\$100"))
        self.assertIn(r"\(未写完", render.render_markdown(r"\(未写完"))
        self.assertIn("$99,<math ", render.render_markdown("$99,$x$"))
        for formula in (r"\frac{x}", r"\left(x", r"\sqrt[3{x}", r"x_{1", r"x^", r"x^2^3",
                        r"\href{javascript:alert(1)}{<script>}", "{" * 200 + "x" + "}" * 200):
            with self.subTest(formula=formula):
                html = render.render_markdown("$" + formula + "$")
                self.assertIn("<code>" + escape(formula) + "</code>", html)
                self.assertNotIn("<math ", html)


if __name__ == "__main__":
    unittest.main()
