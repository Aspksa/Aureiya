"""Personal task schedule variants, recurring history and real local reminders."""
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


class AyariTaskTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"db.sqlite3"
        self.store=WorkTools(self.path)
        self.now=datetime(2027,1,1,0,0,tzinfo=timezone.utc) # UTC+10 10:00
    def tearDown(self):
        self.temp.cleanup()

    def add(self,**kwargs):
        return self.store.action("attendant","task_add",{"title":"Задача",**kwargs})

    def test_all_day_timed_duration_and_drag_equivalent(self):
        with patch("worktools._now",return_value=self.now):
            all_day=self.add(all_day_date="2027-01-01",category="personal")
            self.assertIsNone(all_day["due_at"])
            self.assertIsNone(all_day["start_at"])
            self.assertFalse(all_day["overdue"])
            timed=self.add(start_at="2027-01-02T23:30:00+10:00",duration_minutes=90)
            self.assertEqual(timed["start_at"],"2027-01-02T13:30:00+00:00")
            self.assertEqual(timed["due_at"],"2027-01-02T15:00:00+00:00")
            month=self.store.calendar_month("attendant",2027,1)
            self.assertEqual(month["days"][0]["tasks"][0]["id"],all_day["id"])
            self.assertEqual(month["days"][1]["tasks"][0]["id"],timed["id"])
            self.assertEqual(month["days"][2]["count"],0)
            self.assertEqual(month["undated_count"],0)
            self.assertEqual(self.store.state("attendant")["reminders"]["due"],1)
            # Drag a timed item to a new start; duration retained and end recomputed.
            moved=self.store.action("attendant","task_update",{"id":timed["id"],
                    "start_at":"2027-01-04T08:00:00+10:00","due_at":None})
            self.assertEqual(moved["due_at"],"2027-01-03T23:30:00+00:00")
            self.assertEqual(moved["duration_minutes"],90)
            month=self.store.calendar_month("attendant",2027,1)
            self.assertEqual(month["days"][1]["count"],0)
            self.assertEqual(month["days"][3]["tasks"][0]["id"],timed["id"])
            # Switch to all day with explicit clears, without manufacturing midnight.
            changed=self.store.action("attendant","task_update",{"id":timed["id"],
                        "all_day_date":"2027-01-03","start_at":None,"duration_minutes":None,"due_at":None})
            self.assertIsNone(changed["due_at"])
            self.assertEqual(changed["all_day_date"],"2027-01-03")
            # All-day dates remain the owner's date even in a different displayed offset.
            shifted=self.store.calendar_month("attendant",2027,1,-600)
            self.assertEqual(shifted["days"][2]["tasks"][0]["id"],timed["id"])
        with patch("worktools._now",return_value=datetime(2027,1,1,14,0,tzinfo=timezone.utc)):
            by={x["id"]:x for x in self.store.state("attendant")["tasks"]}
            self.assertTrue(by[all_day["id"]]["overdue"])
            self.assertEqual(self.store.state("attendant")["reminders"]["overdue"],1)

    def test_schedule_and_metadata_validation(self):
        cases=[
            {"all_day_date":"2027-01-01","due_at":"2027-01-01T10:00:00+10:00"},
            {"all_day_date":"2027-02-30"},{"start_at":"2027-01-01T10:00:00+10:00"},
            {"duration_minutes":30},{"start_at":"2027-01-01T10:00:00+10:00","duration_minutes":False},
            {"start_at":"2027-01-01T10:00:00+10:00","duration_minutes":30,"due_at":"2027-01-01T12:00:00+10:00"},
            {"reminder_minutes":[15]},{"all_day_date":"2027-01-01","reminder_minutes":[15]},
            {"due_at":"2027-01-01T10:00:00+10:00","reminder_minutes":[15,15]},
            {"category":"injected"},{"checklist":[{"text":"x","done":"yes"}]},
            {"links":[{"title":"bad","url":"javascript:alert(1)"}]},
            {"repeat":"daily"},{"all_day_date":"2027-01-02","repeat":"weekly","repeat_until":"2027-01-01"},
            {"document_ids":[999]},
        ]
        for data in cases:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):self.add(**data)
        with self.assertRaises(ValueError):
            self.store.action("elder","task_add",{"title":"x","all_day_date":"2027-01-01"})
        self.assertEqual(self.store.state("attendant")["tasks"],[])

    def test_checklist_links_documents_and_completed_history(self):
        doc=self.store.action("attendant","document_add",{"name":"Набросок.txt","text":"Личный текст"})
        foreign=self.store.action("elder","document_add",{"name":"Чужой.txt","text":"Чужая заметка"})
        with self.assertRaises(ValueError):
            self.add(document_ids=[foreign["id"]])
        task=self.add(category="work",checklist=[{"text":"Первое","done":False},{"text":"Второе","done":False}],
                      document_ids=[doc["id"]],links=[{"title":"Источник","url":"https://example.com/doc"}])
        self.assertEqual(task["linked_documents"][0]["name"],"Набросок.txt")
        self.assertTrue(task["linked_documents"][0]["available"])
        changed=self.store.action("attendant","task_checklist_toggle",{"id":task["id"],"index":0,"done":True})
        self.assertTrue(changed["checklist"][0]["done"])
        with self.assertRaises(ValueError):
            self.store.action("elder","task_checklist_toggle",{"id":task["id"],"index":0,"done":False})
        self.store.action("attendant","document_delete",{"id":doc["id"]})
        changed=self.store.action("attendant","task_update",{"id":task["id"],"status":"done"})
        self.assertFalse(changed["linked_documents"][0]["available"])
        self.assertTrue(changed["checklist"][0]["done"])
        history=self.store.action("attendant","task_history",{"limit":1})
        self.assertEqual(history["total"],1)
        self.assertEqual(history["tasks"][0]["id"],task["id"])
        with self.assertRaises(ValueError):
            self.store.action("elder","task_history",{})
        self.assertEqual(self.store.action("attendant","task_history",{"offset":1})["tasks"],[])

    def test_actual_reminder_due_ack_and_reschedule(self):
        with patch("worktools._now",return_value=self.now):
            task=self.add(start_at="2027-01-01T10:30:00+10:00",duration_minutes=60,reminder_minutes=[30,0])
            state=self.store.state("attendant")
            self.assertEqual(state["notification_count"],1)
            first=state["notifications"][0]
            self.assertEqual(first["task_id"],task["id"])
            self.assertEqual(first["reminder_minutes"],30)
            self.assertEqual(first["scheduled_at"],"2027-01-01T00:00:00+00:00")
            self.assertEqual(self.store.state("elder")["notifications"],[])
            with self.assertRaises(ValueError):
                self.store.action("elder","reminder_ack",{"notification_id":first["id"]})
            self.store.action("attendant","reminder_ack",{"notification_id":first["id"]})
            self.store.action("attendant","reminder_ack",{"notification_id":first["id"]})
            self.assertEqual(self.store.state("attendant")["notification_count"],0)
            # Status/title update alone does not recreate acknowledged reminders.
            self.store.action("attendant","task_update",{"id":task["id"],"title":"Новый заголовок"})
            self.assertEqual(self.store.state("attendant")["notification_count"],0)
            # Reschedule rebuilds only new actual trigger timestamps.
            self.store.action("attendant","task_update",{"id":task["id"],"start_at":"2027-01-01T10:15:00+10:00","due_at":None})
            reminder=self.store.state("attendant")["notifications"][0]
            self.assertNotEqual(reminder["id"],first["id"])
            self.assertEqual(reminder["scheduled_at"],"2026-12-31T23:45:00+00:00")
            self.store.action("attendant","task_update",{"id":task["id"],"status":"done"})
            self.assertEqual(self.store.state("attendant")["notification_count"],0)

    def test_recurring_daily_idempotent_independent_reschedule_and_delete(self):
        with patch("worktools._now",return_value=self.now):
            seed=self.add(all_day_date="2027-01-01",repeat="daily",repeat_until="2027-01-05",
                          checklist=[{"text":"Проверить","done":True}])
            self.assertTrue(seed["series_active"])
            week=self.store.calendar("attendant","2027-01-01")
            rows=[d["tasks"][0] for d in week["days"][:5]]
            self.assertEqual(len({x["series_id"] for x in rows}),1)
            self.assertEqual([x["occurrence_key"] for x in rows],[f"2027-01-0{i}" for i in range(1,6)])
            self.assertFalse(rows[1]["checklist"][0]["done"])
            self.store.action("attendant","task_update",{"id":rows[0]["id"],"status":"done"})
            self.store.action("attendant","task_delete",{"id":rows[1]["id"]})
            moved=self.store.action("attendant","task_update",{"id":rows[2]["id"],"all_day_date":"2027-01-10"})
            self.assertEqual(moved["occurrence_key"],"2027-01-03")
            with self.assertRaises(ValueError):
                self.store.action("attendant","task_update",{"id":seed["id"],"repeat":"weekly"})
            reopened=WorkTools(self.path)
            month=reopened.calendar_month("attendant",2027,1)
            self.assertEqual(month["task_count"],4)
            self.assertEqual(month["days"][1]["count"],0)
            self.assertEqual(month["days"][2]["count"],0)
            self.assertEqual(month["days"][9]["tasks"][0]["id"],rows[2]["id"])
            stopped=reopened.action("attendant","recurrence_stop",{"id":seed["id"]})
            self.assertEqual(stopped["cancelled_count"],2)
            final=reopened.calendar_month("attendant",2027,1)
            self.assertEqual(final["days"][0]["tasks"][0]["status"],"done")
            self.assertEqual(final["days"][9]["tasks"][0]["status"],"open")
            self.assertEqual(final["days"][3]["tasks"][0]["status"],"cancelled")
            self.assertFalse(final["days"][9]["tasks"][0]["series_active"])

    def test_monthly_weekly_recurrence_and_bounds(self):
        with patch("worktools._now",return_value=self.now):
            self.add(all_day_date="2027-01-31",repeat="monthly",repeat_until="2027-04-30")
            self.add(start_at="2027-01-02T09:00:00+10:00",duration_minutes=45,
                     repeat="weekly",repeat_until="2027-01-16")
            year=self.store.calendar_year("attendant",2027)
            rows=self.store.state("attendant")["tasks"]
            month=[x["all_day_date"] for x in rows if x["repeat"]=="monthly"]
            self.assertEqual(set(month),{"2027-01-31","2027-02-28","2027-03-31","2027-04-30"})
            weekly=[x for x in rows if x["repeat"]=="weekly"]
            self.assertEqual({x["occurrence_key"] for x in weekly},{"2027-01-02","2027-01-09","2027-01-16"})
            self.assertTrue(all(x["duration_minutes"]==45 for x in weekly))
            self.assertEqual(year["task_count"],7)
            self.add(all_day_date="2027-01-01",repeat="daily")
            with patch("ayari_tasks.MAX_EXPANSION",2):
                result=self.store.calendar_year("attendant",2027)
                self.assertTrue(result["recurrence_pending"])
            # Later calls advance the same cursor; no duplicate dates.
            year=self.store.calendar_year("attendant",2027)
            self.assertEqual(year["task_count"],365+7)
            self.assertFalse(year["recurrence_pending"])
            self.assertEqual(self.store.calendar_year("attendant",2027)["task_count"],365+7)

    def test_assignment_idempotency_scope_all_day_metadata_and_delete_tombstone(self):
        key=str(uuid.uuid4())
        payload={"title":"Поручение","note":"Личный текст","all_day_date":"2027-01-02",
                 "category":"work","assignment_key":key}
        one=self.store.action("elder","task_assign",payload)
        two=self.store.action("elder","task_assign",payload)
        self.assertEqual(one["id"],two["id"])
        self.assertEqual(one["all_day_date"],"2027-01-02")
        self.assertNotIn("note",one)
        self.assertNotIn("category",one)
        self.assertEqual(len(self.store.state("attendant")["tasks"]),1)
        self.assertEqual(self.store.state("attendant")["tasks"][0]["category"],"work")
        with self.assertRaises(ValueError):
            self.store.action("elder","task_assign",dict(payload,title="Другое"))
        # Same UUID scoped to another supervisor is an independent user action.
        other=self.store.action("younger","task_assign",payload)
        self.assertNotEqual(other["id"],one["id"])
        self.store.action("attendant","task_delete",{"id":one["id"]})
        with self.assertRaises(ValueError):
            WorkTools(self.path).action("elder","task_assign",payload)
        self.assertEqual(len(self.store.state("attendant")["tasks"]),1)

    def test_legacy_task_migration_defaults(self):
        path=Path(self.temp.name)/"legacy.sqlite3"
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("""CREATE TABLE work_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,agent TEXT NOT NULL,
                title TEXT NOT NULL,note TEXT NOT NULL,due_at TEXT,priority TEXT NOT NULL,status TEXT NOT NULL,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,assigned_by TEXT,assigned_at TEXT)""")
            conn.execute("""INSERT INTO work_tasks(agent,title,note,due_at,priority,status,created_at,updated_at)
                VALUES('attendant','Legacy','Keep me','2027-01-01T00:00:00+00:00','normal','open',
                '2026-12-01T00:00:00+00:00','2026-12-01T00:00:00+00:00')""")
        new=WorkTools(path)
        row=new.state("attendant")["tasks"][0]
        self.assertEqual(row["id"],1)
        self.assertEqual(row["note"],"Keep me")
        self.assertEqual(row["due_at"],"2027-01-01T00:00:00+00:00")
        self.assertEqual(row["repeat"],"none")
        self.assertEqual(row["category"],"none")
        self.assertIsNone(row["all_day_date"])
        self.assertEqual(row["checklist"],[])
        self.assertEqual(WorkTools(path).state("attendant")["tasks"][0],row)

if __name__=="__main__":
    unittest.main()
