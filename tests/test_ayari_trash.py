"""Private task trash identity, reminder, recurrence and migration regression."""
import json
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from worktools import WorkTools


class AyariTrashTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"db.sqlite3"
        self.store=WorkTools(self.path)
        self.now=datetime(2027,1,1,0,0,tzinfo=timezone.utc)
    def tearDown(self):
        self.temp.cleanup()

    def add(self,**kwargs):
        return self.store.action("attendant","task_add",{"title":"Задача",**kwargs})

    def test_roundtrip_exact_metadata_reminders_and_ack(self):
        with patch("worktools._now",return_value=self.now):
            doc=self.store.action("attendant","document_add",{"name":"Записка.txt","text":"Личное"})
            task=self.add(title="Проверка",note="Личная заметка",category="work",
                          start_at="2027-01-01T10:30:00+10:00",duration_minutes=60,
                          reminder_minutes=[0,30],document_ids=[doc["id"]],
                          links=[{"title":"Документ","url":"https://example.com/doc"}],
                          checklist=[{"text":"Готово","done":True},{"text":"Осталось","done":False}])
            before=self.store.state("attendant")
            first=before["notifications"][0]
            self.store.action("attendant","reminder_ack",{"notification_id":first["id"]})
            with self.store.db() as conn:
                row_before=dict(conn.execute("SELECT * FROM work_tasks WHERE id=?",(task["id"],)).fetchone())
                reminders_before=[dict(r) for r in conn.execute(
                    "SELECT * FROM work_task_reminders WHERE task_id=? ORDER BY id",(task["id"],))]
            moved=self.store.action("attendant","task_delete",{"id":task["id"]})
            self.assertEqual(moved,{"deleted":task["id"],"trashed":True})
            self.assertEqual(self.store.state("attendant")["tasks"],[])
            self.assertEqual(self.store.state("attendant")["trash_count"],1)
            self.assertEqual(self.store.state("attendant")["notifications"],[])
            self.assertEqual(self.store.calendar_month("attendant",2027,1)["task_count"],0)
            trash=self.store.action("attendant","task_trash_list",{})
            self.assertEqual(trash["total"],1)
            archived=trash["tasks"][0]
            self.assertEqual(archived["note"],task["note"])
            self.assertEqual(archived["document_ids"],task["document_ids"])
            self.assertEqual(archived["links"],task["links"])
            self.assertTrue(archived["restore_available"])
        later=datetime(2027,1,1,0,30,tzinfo=timezone.utc)
        with patch("worktools._now",return_value=later):
            restarted=WorkTools(self.path)
            restored=restarted.action("attendant","task_trash_restore",{"id":task["id"]})
            self.assertTrue(restored["restored"])
            self.assertEqual(restored["id"],task["id"])
            self.assertEqual(restored["restore_note"],"")
            self.assertEqual(restarted.action("attendant","task_trash_list",{})["total"],0)
            state=restarted.state("attendant")
            self.assertEqual(state["trash_count"],0)
            self.assertEqual(state["notification_count"],1)
            self.assertEqual(state["notifications"][0]["reminder_minutes"],0)
            self.assertNotEqual(state["notifications"][0]["id"],first["id"])
            self.assertEqual(restarted.calendar_month("attendant",2027,1)["task_count"],1)
            with restarted.db() as conn:
                row_after=dict(conn.execute("SELECT * FROM work_tasks WHERE id=?",(task["id"],)).fetchone())
                reminders_after=[dict(r) for r in conn.execute(
                    "SELECT * FROM work_task_reminders WHERE task_id=? ORDER BY id",(task["id"],))]
            self.assertEqual(row_before,row_after)
            self.assertEqual(reminders_before,reminders_after)
            with self.assertRaises(ValueError):
                restarted.action("attendant","task_trash_restore",{"id":task["id"]})

    def test_scope_and_assignment_key_survives_trash_restore_purge(self):
        key=str(uuid.uuid4())
        payload={"title":"Поручение","note":"Секрет","all_day_date":"2027-01-01","assignment_key":key}
        item=self.store.action("elder","task_assign",payload)
        self.store.action("attendant","task_delete",{"id":item["id"]})
        for agent in ("elder","empress","younger"):
            state=self.store.state(agent)
            self.assertEqual(state["trash_count"],0)
            self.assertEqual(state["assigned_tasks"],[])
            self.assertNotIn("Секрет",json.dumps(state,ensure_ascii=False))
            for action,data in (("task_trash_list",{}),("task_trash_restore",{"id":item["id"]}),
                                ("task_trash_purge",{"id":item["id"],"confirm":True})):
                with self.assertRaises(ValueError):
                    self.store.action(agent,action,data)
        with self.assertRaises(ValueError):
            self.store.action("elder","task_assign",payload)
        self.store.action("attendant","task_trash_restore",{"id":item["id"]})
        retry=self.store.action("elder","task_assign",payload)
        self.assertEqual(retry["id"],item["id"])
        self.assertNotIn("note",retry)
        self.store.action("attendant","task_delete",{"id":item["id"]})
        for invalid in ({},{"confirm":False},{"confirm":1},{"confirm":"true"}):
            with self.assertRaises(ValueError):
                self.store.action("attendant","task_trash_purge",{"id":item["id"],**invalid})
        purged=self.store.action("attendant","task_trash_purge",{"id":item["id"],"confirm":True})
        self.assertEqual(purged["purged"],item["id"])
        self.assertIn("резервные копии",purged["note"])
        with self.assertRaises(ValueError):
            self.store.action("elder","task_assign",payload)
        with self.assertRaises(ValueError):
            self.store.action("attendant","task_trash_restore",{"id":item["id"]})
        self.assertEqual(self.store.state("attendant")["tasks"],[])
        private=self.store.action("elder","task_add",{"title":"Другой владелец"})
        self.assertEqual(self.store.action("elder","task_delete",{"id":private["id"]}),{"deleted":private["id"]})
        self.assertEqual(self.store.action("attendant","task_trash_list",{})["total"],0)

    def test_recurring_occurrence_restore_no_restart_or_duplicate(self):
        with patch("worktools._now",return_value=self.now):
            seed=self.add(all_day_date="2027-01-01",repeat="daily",repeat_until="2027-01-05")
            rows=[d["tasks"][0] for d in self.store.calendar("attendant","2027-01-01")["days"][:5]]
            occurrence=rows[2]
            self.store.action("attendant","task_delete",{"id":occurrence["id"]})
            self.assertEqual(self.store.calendar_year("attendant",2027)["task_count"],4)
            self.assertEqual(self.store.calendar_year("attendant",2027)["task_count"],4)
            restored=self.store.action("attendant","task_trash_restore",{"id":occurrence["id"]})
            self.assertEqual(restored["occurrence_key"],occurrence["occurrence_key"])
            self.assertEqual(restored["series_id"],seed["series_id"])
            self.assertEqual(self.store.calendar_year("attendant",2027)["task_count"],5)
            self.store.action("attendant","task_delete",{"id":occurrence["id"]})
            self.store.action("attendant","recurrence_stop",{"id":seed["id"]})
            archive=self.store.action("attendant","task_trash_list",{})["tasks"][0]
            self.assertTrue(archive["restore_available"])
            self.assertIn("отменённая",archive["restore_note"])
            restored=self.store.action("attendant","task_trash_restore",{"id":occurrence["id"]})
            self.assertEqual(restored["status"],"cancelled")
            self.assertIn("не возобновляются",restored["restore_note"])
            self.assertFalse(restored["series_active"])
            self.assertEqual(self.store.calendar_year("attendant",2027)["task_count"],5)
            self.store.action("attendant","task_delete",{"id":occurrence["id"]})
            self.store.action("attendant","task_trash_purge",{"id":occurrence["id"],"confirm":True})
            self.assertEqual(self.store.calendar_year("attendant",2027)["task_count"],4)

    def test_completed_history_and_pagination_no_expiry(self):
        with patch("worktools._now",return_value=self.now):
            ids=[]
            for n in range(3):
                task=self.add(title=f"Задача {n}")
                ids.append(task["id"])
                done=self.store.action("attendant","task_update",{"id":task["id"],"status":"done"})
                self.store.action("attendant","task_delete",{"id":task["id"]})
            self.assertEqual(self.store.action("attendant","task_history",{})["total"],0)
        with patch("worktools._now",return_value=datetime(2030,1,1,tzinfo=timezone.utc)):
            archive=self.store.action("attendant","task_trash_list",{"limit":1,"offset":1})
            self.assertEqual(archive["total"],3)
            self.assertEqual([x["id"] for x in archive["tasks"]],[ids[1]])
            restored=self.store.action("attendant","task_trash_restore",{"id":ids[-1]})
            self.assertEqual(restored["status"],"done")
            self.assertEqual(restored["completed_at"],done["completed_at"])
            self.assertEqual(self.store.action("attendant","task_history",{})["total"],1)
            self.assertEqual(self.store.action("attendant","task_trash_list",{})["total"],2)
            for args in ({"limit":0},{"limit":101},{"offset":-1},{"offset":True}):
                with self.assertRaises(ValueError):
                    self.store.action("attendant","task_trash_list",args)

    def test_restore_identity_conflicts_fail_closed(self):
        task=self.add(title="Оригинал")
        self.store.action("attendant","task_delete",{"id":task["id"]})
        with self.store.db() as conn:
            conn.execute("""INSERT INTO work_tasks(id,agent,title,note,priority,status,created_at,updated_at)
                VALUES(?,'elder','Другое','', 'normal','open','2027-01-01T00:00:00+00:00',
                       '2027-01-01T00:00:00+00:00')""",(task["id"],))
        archive=self.store.action("attendant","task_trash_list",{})["tasks"][0]
        self.assertFalse(archive["restore_available"])
        with self.assertRaises(ValueError):
            self.store.action("attendant","task_trash_restore",{"id":task["id"]})
        self.assertEqual(self.store.action("attendant","task_trash_list",{})["total"],1)
        self.assertEqual(self.store.state("elder")["tasks"][0]["title"],"Другое")

    def test_reminder_conflict_retains_archive(self):
        task=self.add(start_at="2027-01-01T10:00:00+10:00",duration_minutes=15,reminder_minutes=[0])
        with self.store.db() as conn:
            reminder=dict(conn.execute("SELECT * FROM work_task_reminders WHERE task_id=?",(task["id"],)).fetchone())
        self.store.action("attendant","task_delete",{"id":task["id"]})
        other=self.add(title="Другая")
        with self.store.db() as conn:
            conn.execute("""INSERT INTO work_task_reminders(id,task_id,trigger_at,reminder_minutes)
                VALUES(?,?,?,?)""",(reminder["id"],other["id"],reminder["trigger_at"],0))
        self.assertFalse(self.store.action("attendant","task_trash_list",{})["tasks"][0]["restore_available"])
        with self.assertRaises(ValueError):
            self.store.action("attendant","task_trash_restore",{"id":task["id"]})
        self.assertEqual(self.store.action("attendant","task_trash_list",{})["total"],1)
        self.assertEqual([x["id"] for x in self.store.state("attendant")["tasks"]],[other["id"]])

    def test_legacy_migration_does_not_change_live_task_or_autoincrement(self):
        path=Path(self.temp.name)/"legacy.sqlite3"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("""CREATE TABLE work_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,agent TEXT NOT NULL,
                title TEXT NOT NULL,note TEXT NOT NULL,due_at TEXT,priority TEXT NOT NULL,status TEXT NOT NULL,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,assigned_by TEXT,assigned_at TEXT)""")
            conn.execute("""INSERT INTO work_tasks(agent,title,note,due_at,priority,status,created_at,updated_at)
                VALUES('attendant','Legacy','Keep me','2027-01-01T00:00:00+00:00','normal','open',
                '2026-12-01T00:00:00+00:00','2026-12-01T00:00:00+00:00')""")
        new=WorkTools(path)
        old=new.state("attendant")["tasks"][0]
        self.assertEqual(old["id"],1)
        self.assertEqual(old["note"],"Keep me")
        new.action("attendant","task_delete",{"id":old["id"]})
        fresh=new.action("attendant","task_add",{"title":"Новая"})
        self.assertGreater(fresh["id"],old["id"])
        restored=WorkTools(path).action("attendant","task_trash_restore",{"id":old["id"]})
        self.assertEqual(restored["id"],old["id"])
        self.assertEqual(restored["note"],old["note"])
        latest=WorkTools(path).action("attendant","task_add",{"title":"Следующая"})
        self.assertGreater(latest["id"],fresh["id"])

    def test_week_spanning_intervals_actual_and_not_double_counted(self):
        # Local week begins 2027-01-04 00:00 UTC+10.
        with patch("worktools._now",return_value=self.now):
            cross=self.add(start_at="2027-01-03T23:30:00+10:00",duration_minutes=90)
            exact_end=self.add(start_at="2027-01-03T23:30:00+10:00",duration_minutes=30)
            inside=self.add(start_at="2027-01-04T00:00:00+10:00",duration_minutes=60)
            self.add(all_day_date="2027-01-03")
            # Scope: an elder's ordinary due timestamp cannot become a span.
            self.store.action("elder","task_add",{"title":"Не Аяри","due_at":"2027-01-04T01:00:00+10:00"})
            week=self.store.calendar("attendant","2027-01-04")
            self.assertEqual(week["spanning_count"],1)
            self.assertEqual([x["id"] for x in week["spanning_tasks"]],[cross["id"]])
            self.assertFalse(week["spanning_truncated"])
            self.assertEqual(week["task_count"],1)
            self.assertEqual(week["days"][0]["tasks"][0]["id"],inside["id"])
            self.assertNotIn(exact_end["id"],[x["id"] for x in week["spanning_tasks"]])
            self.store.action("attendant","task_delete",{"id":cross["id"]})
            self.assertEqual(self.store.calendar("attendant","2027-01-04")["spanning_count"],0)
            self.assertNotIn("spanning_tasks",self.store.calendar_month("attendant",2027,1))

    def test_week_spanning_exact_count_and_bound(self):
        stamp="2027-01-01T00:00:00+00:00"
        begin="2027-01-03T13:30:00+00:00"
        end="2027-01-03T15:00:00+00:00"
        with self.store.db() as conn:
            conn.executemany("""INSERT INTO work_tasks(agent,title,note,priority,status,created_at,updated_at,
                start_at,duration_minutes,due_at) VALUES('attendant',?,'','normal','open',?,?,?,90,?)""",
                [(f"Spanning {n}",stamp,stamp,begin,end) for n in range(101)])
        week=self.store.calendar("attendant","2027-01-04")
        self.assertEqual(week["spanning_count"],101)
        self.assertEqual(len(week["spanning_tasks"]),100)
        self.assertTrue(week["spanning_truncated"])
        self.assertEqual(week["task_count"],0)

if __name__=="__main__":
    unittest.main()
