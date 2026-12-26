"""Integration checks with a real local Thread and a separate discussion directory."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cosmesh.cli import main
from cosmesh.threads import initialize, Workbench


class RoundTableSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.tables = base / "tables"
        self.work = base / "data" / "work"
        env = patch.dict(os.environ, COSMESH_DATA_DIR=str(self.work.parent),
                         COSMESH_PROFILE_DIR=str(base / "profile"))
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *args):
        output = io.StringIO()
        with redirect_stdout(output):
            status = main(["roundtable", "--root", str(self.tables), *args, "--json"])
        result = json.loads(output.getvalue())
        self.assertEqual(status, 0, result)
        self.assertEqual(result["sync"]["state"], "local_only")
        return result["data"]

    def test_read_committed_source_without_recovery_or_publication(self):
        initialize(self.work, "alice")
        wb = Workbench(self.work)
        with wb.base.locked():
            wb.load()
            tid = wb.create("Research", body="local source content")["id"]

        def work_snapshot():
            return {f: f.read_bytes() for f in self.work.rglob("*") if f.is_file()}

        before = work_snapshot()
        with patch("cosmesh.store.Store.recover", side_effect=AssertionError), \
             patch("cosmesh.workspace_progress.after_command", side_effect=AssertionError):
            row = self.cli("create", "--thread", tid, "--seat", "A", "--topic", "Ideas",
                           "--converge-in", "1h", "--end-in", "2h")
            packet = self.cli("source", row["name"])
            self.assertEqual(packet["thread"], tid)
            self.assertIn("local source content", json.dumps(packet))
            self.assertNotIn("local_locations", packet)
            self.cli("post", row["id"], "--seat", "A", "--body", "independent idea")
            self.cli("export", row["id"], "--seat", "A")
        self.assertEqual(before, work_snapshot())
        for path in self.tables.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"local source content", path.read_bytes())

    def test_list_has_no_setup_side_effects(self):
        self.assertEqual(self.cli("list"), [])
        self.assertFalse(self.tables.exists())
        self.assertFalse(self.work.exists())

    def test_custom_table_root_cannot_write_to_thread_store(self):
        initialize(self.work, "alice")
        with redirect_stdout(io.StringIO()) as output:
            status = main(["roundtable", "--root", str(self.work / "tables"), "create",
                           "--seat", "A", "--topic", "Ideas", "--converge-in", "1h",
                           "--end-in", "2h", "--json"])
        self.assertNotEqual(status, 0)
        self.assertEqual(json.loads(output.getvalue())["error"]["code"], "INPUT_INVALID")
        self.assertFalse((self.work / "tables").exists())

    def test_global_dry_run_cannot_create_a_table(self):
        with redirect_stdout(io.StringIO()) as output:
            status = main(["--dry-run", "roundtable", "--root", str(self.tables), "create",
                           "--seat", "A", "--topic", "Ideas", "--converge-in", "1h",
                           "--end-in", "2h", "--json"])
        self.assertNotEqual(status, 0)
        self.assertFalse(json.loads(output.getvalue())["ok"])
        self.assertFalse(self.tables.exists())
