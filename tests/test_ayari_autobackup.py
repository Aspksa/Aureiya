"""Automatic local backups use synthetic temporary databases only."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from server import Application, create_server
from ayari_autobackup import AutoBackup, MAX_DAILY_ATTEMPTS
from ayari_backup import backup


class AutoBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "database.sqlite3"
        self.now = datetime(2026, 12, 30, 13, 30, tzinfo=timezone.utc)
        self.app = Application(self.path)
        self.dir = self.path.parent / "backups"

    def tearDown(self):
        self.temp.cleanup()

    def populate(self):
        self.app.memory.add("elder", {"kind": "fact", "title": "Секрет",
                                      "text": "CONFIDENTIAL TEST ONLY"})

    def runner(self, **kw):
        return AutoBackup(self.path, enabled=True, clock=lambda: self.now, **kw)

    def test_empty_then_populated_local_only_and_restart(self):
        run = self.runner()
        self.assertFalse(run.tick())
        self.assertEqual(run.status()["status"], "waiting")
        self.assertFalse(self.dir.exists())
        self.populate()
        self.assertTrue(run.tick())
        status = run.status()
        self.assertEqual(status["successful_day"], "2026-12-30")
        self.assertEqual(status["status"], "complete")
        self.assertEqual(status["timezone"], "UTC+10")
        self.assertTrue(status["includes_private_history"])
        self.assertNotIn(str(self.path), json.dumps(status))
        self.assertNotIn("CONFIDENTIAL", json.dumps(status))
        first = self.dir / status["last_success"]["name"]
        with closing(sqlite3.connect(first)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertIn("CONFIDENTIAL TEST ONLY", "\n".join(db.iterdump()))
        prior = first.read_bytes()
        self.assertFalse(self.runner().tick())
        self.assertEqual(len(list(self.dir.glob("*.sqlite3"))), 1)
        # 14:00 UTC means midnight in Vladivostok, same UTC date.
        self.now += timedelta(minutes=31)
        self.assertTrue(self.runner().tick())
        self.assertEqual(len(list(self.dir.glob("*.sqlite3"))), 2)
        self.assertEqual(first.read_bytes(), prior)
        # A backwards wall clock must not create another copy for old days.
        self.now -= timedelta(days=1)
        self.assertFalse(self.runner().tick())

    def test_only_personal_schedule_warrants_backup(self):
        weekly={str(i):([{"start":"09:00","end":"17:00"}] if i<5 else []) for i in range(7)}
        self.app.route("/api/ayari/action",{"agent":"attendant","action":"schedule_weekly","weekly":weekly})
        runner=self.runner();self.assertTrue(runner.tick())
        with closing(sqlite3.connect(self.dir/runner.status()["last_success"]["name"])) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM aureiya_personal_weekly").fetchone()[0],1)

    def test_only_trashed_personal_task_still_warrants_backup(self):
        task=self.app.tools.action("attendant","task_add",{"title":"Only in trash"})
        self.app.tools.action("attendant","task_delete",{"id":task["id"]})
        self.assertEqual(self.app.tools.state("attendant")["tasks"],[])
        runner=self.runner();self.assertTrue(runner.tick())
        with closing(sqlite3.connect(self.dir/runner.status()["last_success"]["name"])) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM work_task_trash").fetchone()[0],1)

    def test_failures_persist_backoff_and_retry_limit(self):
        self.populate()
        calls = []
        def failing(*args, **kw):
            calls.append(1)
            raise ValueError("private path/error")
        run = self.runner(snapshot=failing)
        self.assertFalse(run.tick())
        self.assertEqual(run.status()["status"], "error")
        self.assertNotIn("private path", json.dumps(run.status()))
        self.assertFalse(self.runner(snapshot=failing).tick())
        self.assertEqual(len(calls), 1)
        # Move to the following local morning for three same-day attempts.
        self.now += timedelta(hours=10)
        for _ in range(MAX_DAILY_ATTEMPTS):
            self.assertFalse(self.runner(snapshot=failing).tick())
            self.now += timedelta(hours=1)
        self.assertFalse(self.runner(snapshot=failing).tick())
        self.assertEqual(len(calls), MAX_DAILY_ATTEMPTS + 1)

    def test_low_disk_skips_then_succeeds(self):
        self.populate()
        class Disk:
            free = 1
        run = self.runner(disk_usage=lambda _: Disk())
        self.assertFalse(run.tick())
        self.assertIn("Недостаточно", run.status()["error"])
        self.assertFalse(self.dir.exists())
        self.now += timedelta(days=1)
        self.assertTrue(self.runner().tick())

    def test_checkpoint_write_failure_never_repeats_existing_file(self):
        self.populate()
        run = self.runner()
        persist = run._persist
        def fail_final(data):
            if data.get("successful_day"):
                raise sqlite3.OperationalError("simulated failure")
            persist(data)
        with patch.object(run, "_persist", side_effect=fail_final):
            self.assertTrue(run.tick())
            self.assertFalse(run.tick())
        self.assertEqual(len(list(self.dir.glob("*.sqlite3"))), 1)
        self.assertFalse(run.tick())
        self.assertFalse(self.runner().tick())

    def test_fixture_disabled_manual_untouched(self):
        self.populate()
        self.assertEqual(self.app.route("/api/ayari/action", {
            "agent":"attendant", "action":"backup_status"})["status"], "disabled")
        self.assertFalse(self.dir.exists())
        manual = self.app.route("/api/ayari/action", {"agent":"attendant", "action":"backup"})
        self.assertEqual(manual["integrity"], "ok")

    def test_worker_stops_and_integrates_with_real_http(self):
        self.populate()
        srv = create_server(self.path, automatic_backups=True)
        worker = threading.Thread(target=srv.serve_forever)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        url = f"http://127.0.0.1:{srv.server_port}"
        with urlopen(url + "/api/session", timeout=5) as res:
            token = json.load(res)["data"]["csrf"]
        def post(data):
            req = Request(url+"/api/ayari/action", data=json.dumps(data).encode(), headers={
                "Content-Type":"application/json", "X-CSRF-Token":token})
            with urlopen(req, timeout=5) as res:
                return json.load(res)["data"]
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            status = post({"agent":"attendant","action":"backup_status"})
            if status["status"] == "complete":
                break
            time.sleep(.02)
        self.assertEqual(status["status"], "complete")
        self.assertTrue((self.dir / status["last_success"]["name"]).exists())
        for data in ({"agent":"elder","action":"backup_status"},
                     {"agent":"attendant","action":"backup_status","path":"private"}):
            with self.assertRaises(HTTPError) as err:
                post(data)
            self.assertEqual(err.exception.code, 400)
        srv.shutdown()
        srv.server_close()
        worker.join(5)
        self.assertFalse(worker.is_alive())
        self.assertFalse(any(t.name == "aureiya-local-backup" and t.is_alive() for t in threading.enumerate()))
        # No open SQLite handles remain in the copied database.
        file = self.dir / status["last_success"]["name"]
        file.rename(file.with_suffix(".closed"))

    def test_active_worker_shutdown_cancels_snapshot(self):
        self.populate()
        entered = threading.Event()
        stopped = threading.Event()
        def fake(path, *, cancelled):
            entered.set()
            deadline = time.monotonic() + 2
            while not cancelled() and time.monotonic() < deadline:
                time.sleep(.005)
            if cancelled():
                stopped.set()
            raise ValueError("cancelled")
        run = self.runner(snapshot=fake)
        run.start()
        self.assertTrue(entered.wait(2))
        run.close()
        self.assertTrue(stopped.is_set())
        self.assertFalse(run.thread.is_alive())

    def test_cancelled_snapshot_not_published(self):
        self.populate()
        with self.assertRaises(ValueError):
            backup(self.path, cancelled=lambda: True)
        self.assertFalse(list(self.dir.glob("*.sqlite3")))


if __name__ == "__main__":
    unittest.main()
