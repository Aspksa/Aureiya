"""Local full SQLite backup: durable content, no overwrite, private metadata."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import errno
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
import uuid
from unittest.mock import patch

from ayari_backup import backup
from conversation import Conversations
from memory import Memory
from worktools import WorkTools


class AyariBackupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data = Path(self.temp.name) / "data"
        self.data.mkdir()
        self.path = self.data / "aureiya.sqlite3"
        self.backups = self.data / "backups"

    def tearDown(self):
        self.temp.cleanup()

    def _create(self, text="Первый"):
        with closing(sqlite3.connect(self.path)) as conn:
            with conn:
                conn.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, text TEXT)")
                conn.execute("INSERT INTO sample (text) VALUES (?)", (text,))

    def _snapshot(self, info):
        self.assertEqual(info["relative_path"], "backups/" + info["name"])
        self.assertTrue(info["name"].endswith(".sqlite3"))
        path = self.data / info["relative_path"]
        self.assertEqual(path.parent, self.backups)
        self.assertEqual(path.stat().st_size, info["size_bytes"])
        self.assertGreater(info["size_bytes"], 0)
        self.assertEqual(info["integrity"], "ok")
        self.assertTrue(info["local_only"])
        self.assertTrue(info["includes_private_history"])
        self.assertIn("+00:00", info["created_at"])
        self.assertIn("личную историю", info["note"])
        self.assertNotIn(str(self.data), json.dumps(info, ensure_ascii=False))
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
        return path

    def test_entire_real_app_database_including_private_history_and_no_ram_key(self):
        marker = "PRIVATE-API-KEY-ONLY-IN-RAM-92817"
        with patch.dict(os.environ, {"AUREIYA_CLOUD_KEY": "", "AUREIYA_CLOUD_MODEL": ""}):
            chat = Conversations(self.path, provider=lambda key, model, msgs: "Личный ответ")
            chat.configure({"key": marker, "model": "provider/test-model"})
            preview = chat.preview("elder", {"text": "Личный вопрос"})
            self.assertEqual(chat.send("elder", {"request_id": preview["request_id"]})["status"], "complete")
            mem = Memory(self.path)
            mem.add("attendant", {"kind": "fact", "title": "Личная запись", "text": "Конфиденциальная память"})
            mem.add("younger", {"kind": "archive", "title": "Другой агент", "text": "Закрытая история"})
            tools = WorkTools(self.path)
            tools.action("attendant", "task_add", {"title": "Личное поручение", "note": "Приватная записка"})
            with closing(sqlite3.connect(self.path)) as src:
                expected = list(src.iterdump())
            info = backup(self.path)
        path = self._snapshot(info)
        with closing(sqlite3.connect(path)) as dst:
            self.assertEqual(list(dst.iterdump()), expected)
            payload = "\n".join(dst.iterdump())
            self.assertIn("Личный вопрос", payload)
            self.assertIn("Личный ответ", payload)
            self.assertIn("Конфиденциальная память", payload)
            self.assertIn("Закрытая история", payload)
            self.assertIn("Приватная записка", payload)
            self.assertNotIn(marker, payload)
        self.assertNotIn(marker.encode(), path.read_bytes())
        self.assertEqual([x.name for x in self.backups.iterdir()], [path.name])
        # No open SQLite handle is retained by backup(): important on Windows.
        renamed = path.with_suffix(".moved")
        path.rename(renamed)
        renamed.rename(path)

    def test_wal_snapshot_contains_commits_but_not_uncommitted_writes(self):
        with closing(sqlite3.connect(self.path)) as writer:
            self.assertEqual(writer.execute("PRAGMA journal_mode=WAL").fetchone()[0], "wal")
            writer.execute("CREATE TABLE sample (text TEXT)")
            writer.commit()
            writer.execute("INSERT INTO sample VALUES ('committed from WAL')")
            writer.commit()
            self.assertTrue(Path(str(self.path) + "-wal").is_file())
            writer.execute("BEGIN IMMEDIATE")
            writer.execute("INSERT INTO sample VALUES ('uncommitted')")
            dest = self._snapshot(backup(self.path))
            with closing(sqlite3.connect(dest)) as conn:
                self.assertEqual(conn.execute("SELECT text FROM sample").fetchall(), [("committed from WAL",)])
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "delete")
            writer.rollback()
        self.assertEqual([f.name for f in self.backups.iterdir()], [dest.name])

    def test_repeat_and_concurrent_backups_do_not_overwrite_old_snapshot(self):
        self._create()
        first = self._snapshot(backup(self.path))
        original = first.read_bytes()
        with closing(sqlite3.connect(self.path)) as conn:
            with conn:
                conn.execute("INSERT INTO sample (text) VALUES ('Второй')")
        with ThreadPoolExecutor(max_workers=4) as pool:
            backups = list(pool.map(lambda _: backup(self.path), range(4)))
        paths = [self._snapshot(info) for info in backups]
        self.assertEqual(len(set(paths + [first])), 5)
        self.assertEqual(first.read_bytes(), original)
        for path in paths:
            with closing(sqlite3.connect(path)) as conn:
                self.assertEqual(conn.execute("SELECT count(*) FROM sample").fetchone()[0], 2)
        self.assertEqual(set(self.backups.iterdir()), set(paths + [first]))

    def test_portable_filesystem_fallback_without_hardlinks(self):
        self._create()
        with patch("ayari_backup.os.link", side_effect=OSError(errno.EPERM, "not supported")):
            path = self._snapshot(backup(self.path))
        self.assertEqual(list(self.backups.iterdir()), [path])

    def test_forced_filename_collision_on_portable_volume_preserves_previous_file(self):
        self._create()
        self.backups.mkdir()
        fixed = datetime(2026, 12, 30, 1, 2, 3, tzinfo=timezone.utc)
        old_id = uuid.UUID(int=1)
        new_id = uuid.UUID(int=2)
        stamp = fixed.strftime("%Y%m%dT%H%M%S.%fZ")
        existing = self.backups / f"aureiya-{stamp}-{old_id.hex}.sqlite3"
        existing.write_bytes(b"previous backup marker: never overwrite")
        with patch("ayari_backup.datetime") as clock, \
             patch("ayari_backup.uuid.uuid4", side_effect=[old_id, new_id]), \
             patch("ayari_backup.os.link", side_effect=OSError(errno.EPERM, "not supported")):
            clock.now.return_value = fixed
            dest = self._snapshot(backup(self.path))
        self.assertIn(new_id.hex, dest.name)
        self.assertEqual(existing.read_bytes(), b"previous backup marker: never overwrite")
        self.assertEqual(set(self.backups.iterdir()), {existing, dest})

    def test_missing_corrupt_database_or_publish_failure_no_partial_success(self):
        with self.assertRaises(ValueError) as err:
            backup(self.path)
        self.assertNotIn(str(self.path), str(err.exception))
        self.assertFalse(self.path.exists())
        self.assertFalse(self.backups.exists())
        self.path.write_bytes(b"not a SQLite database")
        with self.assertRaises(ValueError):
            backup(self.path)
        self.assertEqual(list(self.backups.iterdir()), [])
        self.path.unlink()
        self._create()
        old = self._snapshot(backup(self.path))
        content = old.read_bytes()
        with patch("ayari_backup.os.link", side_effect=OSError(errno.EPERM, "not supported")), \
             patch("ayari_backup.os.replace", side_effect=OSError(errno.ENOSPC, "disk full")):
            with self.assertRaises(ValueError):
                backup(self.path)
        self.assertEqual(list(self.backups.iterdir()), [old])
        self.assertEqual(old.read_bytes(), content)

    def test_backup_directory_not_a_file_or_redirected_symlink(self):
        self._create()
        self.backups.write_text("Пользовательский файл", encoding="utf-8")
        with self.assertRaises(ValueError):
            backup(self.path)
        self.assertEqual(self.backups.read_text(encoding="utf-8"), "Пользовательский файл")
        self.backups.unlink()
        elsewhere = Path(self.temp.name) / "other"
        elsewhere.mkdir()
        try:
            self.backups.symlink_to(elsewhere, target_is_directory=True)
        except (OSError, NotImplementedError):
            # Some Windows hosts restrict symlink creation; still exercise the
            # exact safety rejection with an ordinary directory and the OS
            # symlink predicate simulated, rather than skipping this test.
            self.backups.mkdir(exist_ok=True)
            original = Path.is_symlink
            with patch.object(Path, "is_symlink", lambda p: p == self.backups or original(p)):
                with self.assertRaises(ValueError):
                    backup(self.path)
            self.assertEqual(list(self.backups.iterdir()), [])
        else:
            with self.assertRaises(ValueError):
                backup(self.path)
            self.assertTrue(self.backups.is_symlink())
        self.assertEqual(list(elsewhere.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
