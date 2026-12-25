"""End-to-end tests. All data lives in temporary, synthetic workspaces."""

import hashlib
import http.client
import json
import sqlite3
import tempfile
import threading
import unittest
import zipfile
from contextlib import closing
from pathlib import Path

from compression import zstd

import app


class PickerTests(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.base = Path(t.name) / "示例 home"
        self.home = app.demo(self.base)
        self.out = self.base / "exports"
        self.picker = app.Picker(self.home, self.out, self.base / "state")
        self.files = sorted((self.home / "sessions").glob("*.jsonl"))
        self.ids = [p.stem[-36:] for p in self.files]
        self.i = self.ids[0]

    def call(self, op, ids=None, **opts):
        events = []
        self.picker.handle(
            dict(op=op, ids=ids, **opts), lambda **data: events.append(data)
        )
        return events[-1]

    def test_loose_sessions_and_state(self):
        rows = self.call("load")["rows"]
        self.assertEqual(len(rows), 4)
        self.assertEqual(sum(r["archive"] for r in rows), 1)
        self.assertNotIn("path", rows[0])
        self.call("save", [self.i])
        self.assertEqual(self.call("load")["saved"], [self.i])

    def test_project_index_and_messages(self):
        with closing(sqlite3.connect(self.home / "state_6.sqlite")) as db:
            db.executescript(
                "create table threads(id,name,cwd);create table projects(id,name,position);create table project_roots(project_id,path);"
            )
            db.executemany(
                "insert into projects values (?,?,?)",
                [("p", "示例", 1), ("q", "子目录", 2), ("e", "空目录", 3)],
            )
            db.executemany(
                "insert into project_roots values (?,?)",
                [("p", str(self.home)), ("q", str(self.home / "sub"))],
            )
            db.execute(
                "insert into threads values (?,?,?)",
                (self.i, "虚构标题", str(self.home / "sub" / "workspace")),
            )
            db.commit()
        with closing(sqlite3.connect(self.home / "thread_history_2.sqlite")) as db:
            db.execute(
                "create table thread_items(thread_id,item_type,item_json,rollout_ordinal)"
            )
            for n, (role, payload) in enumerate(
                [
                    (
                        "userMessage",
                        {"content": [{"type": "text", "text": "测试提问"}]},
                    ),
                    ("agentMessage", {"text": "测试回答"}),
                    ("commandExecution", {"text": "private-tool-output"}),
                ]
            ):
                db.execute(
                    "insert into thread_items values (?,?,?,?)",
                    (self.i, role, json.dumps(payload), n),
                )
            db.commit()
        loaded = self.call("load")
        self.assertEqual(len(loaded["projects"]), 3)
        row = self.picker.rows[self.i]
        self.assertEqual(row["group"], "子目录")
        body = b"".join(app.messages(row)).decode()
        self.assertIn("测试回答", body)
        self.assertNotIn("private-tool-output", body)

    def test_compressed_session_and_selected_only(self):
        file = self.files[0]
        original = file.read_bytes()
        (file.parent / (file.name + ".zst")).write_bytes(zstd.compress(original))
        file.unlink()
        (self.home / "auth.json").write_text("not part of the export")
        self.call("load")
        info = self.call("export", [self.i], confirmed=True, raw=True)
        with zipfile.ZipFile(info["name"]) as z:
            self.assertIsNone(z.testzip())
            manifest = json.loads(z.read("manifest.json"))
            self.assertEqual([r["id"] for r in manifest], [self.i])
            self.assertEqual(z.read(manifest[0]["file"]), original)
            self.assertEqual(
                manifest[0]["sha256"], hashlib.sha256(original).hexdigest()
            )
            self.assertEqual(len(z.namelist()), 4)
            self.assertNotIn("auth.json", z.namelist())
            self.assertNotIn(self.ids[1], str(z.namelist()))

    def test_markdown_and_scan(self):
        with self.files[0].open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "type": "event_msg",
                        "payload": {
                            "type": "user_message",
                            "message": "test@example.org",
                        },
                    }
                )
                + "\n"
            )
        self.call("load")
        self.assertIn("邮箱", app.inspect(self.picker.rows[self.i], False))
        info = self.call("export", [self.i], confirmed=True)
        with zipfile.ZipFile(info["name"]) as z:
            self.assertFalse(any(p.endswith("jsonl") for p in z.namelist()))
            self.assertIn(
                "test@example.org",
                z.read(json.loads(z.read("manifest.json"))[0]["notes"]).decode(),
            )

    def test_bad_selection_and_no_confirmation(self):
        self.call("load")
        for ids in [[], ["../other"], [self.i, self.i], ["missing"]]:
            with self.assertRaises(app.PickerError):
                self.call("export", ids, confirmed=True)
        with self.assertRaises(app.PickerError):
            self.call("export", [self.i])
        self.assertFalse(self.out.exists())

    def test_metadata_mismatch(self):
        self.files[0].write_bytes(self.files[1].read_bytes())
        self.assertTrue(self.call("load")["warnings"])
        self.assertNotIn(self.i, self.picker.rows)

    def test_no_partial_output(self):
        self.call("load")
        with self.files[0].open("ab") as f:
            f.write(b"incomplete")
        with self.assertRaises(app.PickerError):
            self.call("export", [self.i], raw=True, confirmed=True)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_background_agents_skipped(self):
        p = self.files[1]
        text = p.read_text(encoding="utf-8").replace(
            '"cwd":', '"thread_source":"guardian_review","cwd":'
        )
        p.write_text(text, encoding="utf-8")
        self.assertEqual(len(self.call("load")["rows"]), 3)

    def test_loopback_ui(self):
        with app.LocalServer(self.picker) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                for path in ["/", "/style.css", "/app.js"]:
                    with closing(
                        http.client.HTTPConnection(*server.server_address, timeout=5)
                    ) as conn:
                        conn.request("GET", path)
                        resp = conn.getresponse()
                        self.assertEqual(resp.status, 200)
                        self.assertTrue(resp.read())
                with closing(
                    http.client.HTTPConnection(*server.server_address, timeout=5)
                ) as conn:
                    conn.request(
                        "POST",
                        "/api",
                        b'{"op":"load"}',
                        {
                            "Origin": server.origin,
                            "Content-Type": "application/json",
                            "X-Picker": server.key,
                        },
                    )
                    resp = conn.getresponse()
                    self.assertEqual(resp.status, 200)
                    self.assertEqual(len(json.loads(resp.read())["rows"]), 4)
            finally:
                server.shutdown()
                worker.join()


if __name__ == "__main__":
    unittest.main()
