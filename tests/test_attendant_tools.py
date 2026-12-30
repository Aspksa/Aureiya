"""Assignment lifecycle, private scope, calendar and old SQLite migration."""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from worktools import WorkTools

class AttendantToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"db.sqlite3"
        self.store=WorkTools(self.path)
    def tearDown(self):
        self.temp.cleanup()

    def test_explicit_delegation_lifecycle_and_scope(self):
        stamp=datetime(2026,12,30,3,0,tzinfo=timezone.utc)
        with patch("worktools._now",return_value=stamp):
            own=self.store.action("attendant","task_add",{"title":"Личная задача","note":"Личный текст"})
            assigned=self.store.action("elder","task_assign",{
                "title":"Проверить документ","note":"Приватная записка","due_at":"2026-12-30T16:30:00+10:00","priority":"high"})
            other=self.store.action("younger","task_assign",{"title":"Другое поручение","note":"Закрытая заметка"})
            empress=self.store.action("empress","task_assign",{"title":"Заполнить отчёт","note":"Отчёт конфиденциальный"})
        self.assertEqual(assigned["assigned_by"],"elder")
        self.assertEqual(assigned["assigned_at"],stamp.isoformat(timespec="seconds"))
        self.assertEqual(assigned["due_at"],"2026-12-30T06:30:00+00:00")
        self.assertEqual(assigned["status"],"open")
        self.assertNotIn("note",assigned)
        self.assertIsNone(own["assigned_by"])
        self.assertIsNone(own["assigned_at"])
        attendant=self.store.state("attendant")
        self.assertEqual(attendant["assigned_tasks"],[])
        by={r["id"]:r for r in attendant["tasks"]}
        self.assertEqual(by[assigned["id"]]["note"],"Приватная записка")
        self.assertEqual(by[assigned["id"]]["assigned_by"],"elder")
        self.assertEqual(by[empress["id"]]["assigned_by"],"empress")
        for supervisor,item in (("elder",assigned),("younger",other),("empress",empress)):
            outside=self.store.state(supervisor)
            self.assertEqual(outside["tasks"],[])
            self.assertEqual([x["id"] for x in outside["assigned_tasks"]],[item["id"]])
            self.assertNotIn("note",outside["assigned_tasks"][0])
            enc=json.dumps(outside,ensure_ascii=False)
            for private in ("Личная задача","Личный текст","Приватная записка","Закрытая заметка","Отчёт конфиденциальный"):
                self.assertNotIn(private,enc)
            self.assertNotIn("attendant",[o["agent"] for o in outside["overview"]])
            for action,data in (("task_update",{"id":item["id"],"status":"done"}),
                                ("task_delete",{"id":item["id"]})):
                with self.assertRaises(ValueError):
                    self.store.action(supervisor,action,data)
            report=self.store.report(supervisor,"morning")
            self.assertIn(item["title"],report["text"])
            self.assertNotIn("Приватная записка",report["text"])
            self.assertNotIn("Личная задача",report["text"])
            self.assertNotIn("Закрытая заметка",report["text"])
            self.assertNotIn("Отчёт конфиденциальный",report["text"])
        self.assertNotIn("Другое поручение",json.dumps(self.store.state("elder"),ensure_ascii=False))
        self.assertNotIn("Проверить документ",json.dumps(self.store.state("empress"),ensure_ascii=False))
        closed=self.store.action("attendant","task_update",{"id":assigned["id"],"status":"done","note":"Новый личный результат"})
        self.assertEqual(closed["assigned_at"],assigned["assigned_at"])
        self.assertEqual(closed["assigned_by"],"elder")
        self.assertTrue(closed["completed_at"])
        status=self.store.state("elder")["assigned_tasks"][0]
        self.assertEqual(status["status"],"done")
        self.assertNotIn("Новый личный результат",json.dumps(status,ensure_ascii=False))
        restart=WorkTools(self.path)
        self.assertEqual(restart.state("elder")["assigned_tasks"][0]["status"],"done")
        restart.action("attendant","task_delete",{"id":assigned["id"]})
        self.assertEqual(restart.state("elder")["assigned_tasks"],[])
        self.assertEqual(len(restart.state("attendant")["tasks"]),3)

    def test_assignment_metadata_cannot_be_forged_and_validation(self):
        item=self.store.action("elder","task_assign",{"title":"Задание"})
        cases=(
            ("attendant","task_assign",{"title":"Самоназначение"}),
            ("elder","task_assign",{"title":"x","assigned_by":"empress"}),
            ("elder","task_assign",{"title":"x","assigned_at":"2026-12-30"}),
            ("elder","task_assign",{"title":"x","target":"younger"}),
            ("elder","task_assign",{"title":"x","status":"done"}),
            ("elder","task_assign",{"title":"x","due_at":"2026-12-30T12:00"}),
            ("elder","task_assign",{"title":"x","priority":"urgent"}),
            ("attendant","task_add",{"title":"x","assigned_by":"empress"}),
            ("attendant","task_update",{"id":item["id"],"assigned_by":"younger"}),
            ("attendant","task_update",{"id":item["id"],"assigned_at":"2026-12-29"}),
        )
        for agent,action,data in cases:
            with self.subTest(agent=agent,action=action,data=data):
                with self.assertRaises(ValueError):self.store.action(agent,action,data)
        self.assertEqual(self.store.state("attendant")["tasks"][0]["assigned_by"],"elder")
        self.assertEqual(len(self.store.state("attendant")["tasks"]),1)

    def test_calendar_actual_dates_and_scope(self):
        # UTC 14:30 already next local calendar day in Vladivostok.
        now=datetime(2026,12,30,14,30,tzinfo=timezone.utc)
        with patch("worktools._now",return_value=now):
            def add(title,due_at=None):
                return self.store.action("attendant","task_add",{"title":title,"due_at":due_at})
            outside=add("До недели","2026-12-29T13:59:59Z")
            first=add("Начало недели","2026-12-29T14:00:00Z")
            last=add("Последняя секунда","2027-01-05T13:59:59Z")
            later=add("За неделей","2027-01-05T14:00:00Z")
            equal=add("Ровно сейчас","2026-12-30T14:30:00Z")
            open_undated=add("Без срока")
            done=add("Уже выполнено","2026-12-30T08:00:00Z")
            self.store.action("attendant","task_update",{"id":done["id"],"status":"done"})
            closed=add("Закрытая без срока")
            self.store.action("attendant","task_update",{"id":closed["id"],"status":"cancelled"})
            assigned=self.store.action("empress","task_assign",{"title":"Поручение императрицы","note":"Доступно Аяри",
                                                          "due_at":"2026-12-31T09:00:00+10:00"})
            self.store.action("elder","task_add",{"title":"Другое личное дело","due_at":"2026-12-30T12:00:00+10:00"})
            calendar=self.store.action("attendant","calendar",{"start_date":"2026-12-30","offset_minutes":600})
            self.assertEqual(calendar["start_date"],"2026-12-30")
            self.assertEqual(calendar["end_date"],"2027-01-05")
            self.assertEqual(calendar["today"],"2026-12-31")
            self.assertEqual(len(calendar["days"]),7)
            self.assertEqual([t["id"] for t in calendar["days"][0]["tasks"]],[first["id"],done["id"]])
            self.assertEqual([t["id"] for t in calendar["days"][1]["tasks"]],[equal["id"],assigned["id"]])
            self.assertEqual([t["id"] for t in calendar["days"][-1]["tasks"]],[last["id"]])
            self.assertEqual({r["id"] for r in calendar["overdue"]},{outside["id"],first["id"]})
            self.assertEqual([r["id"] for r in calendar["undated"]],[open_undated["id"]])
            self.assertEqual(calendar["undated_count"],1)
            self.assertEqual(calendar["overdue_count"],2)
            self.assertFalse(calendar["truncated"])
            self.assertNotIn("Другое личное дело",json.dumps(calendar,ensure_ascii=False))
            self.assertNotIn(later["id"],[t["id"] for d in calendar["days"] for t in d["tasks"]])
            self.assertEqual(self.store.action("attendant","calendar",{})["start_date"],"2026-12-31")
            negative=self.store.calendar("attendant","2026-12-30",-600)
            self.assertEqual(negative["today"],"2026-12-30")
            self.assertEqual(negative["days"][0]["date"],"2026-12-30")
            for agent in ("elder","younger","empress"):
                with self.assertRaises(ValueError):
                    self.store.action(agent,"calendar",{})
                with self.assertRaises(ValueError):
                    self.store.calendar(agent)

    def test_calendar_validation_and_explicit_truncation(self):
        now=datetime(2026,12,30,10,0,tzinfo=timezone.utc)
        with patch("worktools._now",return_value=now),patch("worktools.CALENDAR_DAY_LIMIT",2),patch("worktools.CALENDAR_QUEUE_LIMIT",2):
            for i in range(3):
                self.store.action("attendant","task_add",{"title":f"Dated {i}","due_at":"2026-12-30T01:00:00Z"})
                self.store.action("attendant","task_add",{"title":f"Undated {i}"})
            result=self.store.calendar("attendant","2026-12-30")
            self.assertTrue(result["truncated"])
            self.assertEqual(result["days"][0]["count"],3)
            self.assertEqual(len(result["days"][0]["tasks"]),2)
            self.assertEqual(result["undated_count"],3)
            self.assertEqual(len(result["undated"]),2)
            self.assertEqual(result["overdue_count"],3)
            self.assertEqual(len(result["overdue"]),2)
        for data in ({"start_date":"20261230"},{"start_date":"2026-02-30"},
                     {"start_date":"9999-12-31"},{"offset_minutes":True},
                     {"offset_minutes":841},{"offset_minutes":-721},{"start_date": ""},
                     {"agent":"elder"}):
            with self.subTest(data=data):
                with self.assertRaises(ValueError):self.store.action("attendant","calendar",data)

    def test_idempotent_legacy_schema_migration(self):
        path=Path(self.temp.name)/"legacy.sqlite3"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("""CREATE TABLE work_tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, title TEXT NOT NULL,
                    note TEXT NOT NULL, due_at TEXT, priority TEXT NOT NULL, status TEXT NOT NULL,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT)""")
            conn.execute("""INSERT INTO work_tasks(agent,title,note,due_at,priority,status,created_at,updated_at,completed_at)
                 VALUES('elder','Старое дело','Старая заметка',NULL,'normal','open','2026-12-01T00:00:00+00:00',
                        '2026-12-01T00:00:00+00:00',NULL)""")
        old=WorkTools(path)
        row=old.state("elder")["tasks"][0]
        self.assertEqual(row["id"],1)
        self.assertEqual(row["title"],"Старое дело")
        self.assertEqual(row["note"],"Старая заметка")
        self.assertIsNone(row["assigned_by"])
        self.assertIsNone(row["assigned_at"])
        assigned=old.action("elder","task_assign",{"title":"Новое поручение"})
        restart=WorkTools(path)
        self.assertEqual(restart.state("elder")["tasks"][0],row)
        self.assertEqual(restart.state("elder")["assigned_tasks"][0]["id"],assigned["id"])
        self.assertEqual(restart.state("attendant")["tasks"][0]["assigned_by"],"elder")
        with closing(sqlite3.connect(path)) as conn:
            columns=[r[1] for r in conn.execute("PRAGMA table_info(work_tasks)")]
            self.assertEqual(columns.count("assigned_by"),1)
            self.assertEqual(columns.count("assigned_at"),1)

if __name__=="__main__":
    unittest.main()
