"""Calendar groups, completion evidence, actual time and stale update guards."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import ayari_tasks
from worktools import WorkTools


class AyariEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"db.sqlite3"
        self.now=datetime(2027,1,1,0,0,tzinfo=timezone.utc)
        with patch("worktools._now",return_value=self.now):
            self.store=WorkTools(self.path)
    def tearDown(self):
        self.temp.cleanup()

    def add(self,**kwargs):
        return self.store.action("attendant","task_add",{"title":"Задача",**kwargs})

    def test_calendar_groups_real_filtered_counts_queues_spans_and_history(self):
        with patch("worktools._now",return_value=self.now):
            personal=self.add(category="work",all_day_date="2027-01-04")
            self.assertEqual(personal["calendar_group"],"personal") # no inference
            work=self.add(calendar_group="work",all_day_date="2027-01-04")
            family=self.add(calendar_group="family",all_day_date="2027-01-04")
            undated=self.add(calendar_group="work")
            overdue=self.add(calendar_group="family",all_day_date="2026-12-31")
            span=self.add(calendar_group="work",start_at="2027-01-03T23:30:00+10:00",duration_minutes=90)
            self.add(calendar_group="family",start_at="2027-01-03T23:40:00+10:00",duration_minutes=90)
            self.assertEqual(self.store.state("attendant")["open_counts_by_calendar"],{"personal":1,"work":3,"family":3})
            self.assertEqual(self.store.state("attendant")["open_count"],7)
            week=self.store.action("attendant","calendar",{"start_date":"2027-01-04","calendar_group":"work"})
            self.assertEqual(week["calendar_group"],"work")
            self.assertEqual(week["task_count"],1)
            self.assertEqual(week["days"][0]["count"],1)
            self.assertEqual(week["days"][0]["tasks"][0]["id"],work["id"])
            self.assertEqual(week["undated_count"],1)
            self.assertEqual(week["undated"][0]["id"],undated["id"])
            self.assertEqual(week["overdue_count"],0)
            self.assertEqual(week["spanning_count"],1)
            self.assertEqual(week["spanning_tasks"][0]["id"],span["id"])
            month=self.store.calendar_month("attendant",2027,1,calendar_group="family")
            self.assertEqual(month["task_count"],2)
            self.assertEqual(month["overdue_count"],1)
            self.assertEqual(month["overdue"][0]["id"],overdue["id"])
            year=self.store.action("attendant","calendar_year",{"year":2027,"calendar_group":"personal"})
            self.assertEqual(year["task_count"],1)
            self.assertEqual(year["calendar_group"],"personal")
            self.assertEqual(year["months"][0]["task_count"],1)
            self.assertEqual(self.store.calendar_year("attendant",2027)["task_count"],5)
            self.store.action("attendant","task_update",{"id":family["id"],"status":"done"})
            self.store.action("attendant","task_update",{"id":work["id"],"status":"done"})
            self.assertEqual(self.store.action("attendant","task_history",{"calendar_group":"work"})["total"],1)
            self.assertEqual(self.store.action("attendant","task_history",{"calendar_group":"family"})["total"],1)
            self.assertEqual(self.store.action("attendant","task_history",{"calendar_group":"personal"})["total"],0)
        for group in ("other",None,"all;DROP TABLE work_tasks"):
            with self.assertRaises(ValueError):
                self.store.action("attendant","calendar_month",{"year":2027,"month":1,"calendar_group":group})
        with self.assertRaises(ValueError):
            self.store.action("elder","calendar",{"calendar_group":"work"})
        with self.assertRaises(ValueError):
            self.add(calendar_group="all")

    def test_group_recurrence_occurrence_and_old_template_migration(self):
        with patch("worktools._now",return_value=self.now):
            seed=self.add(all_day_date="2027-01-01",calendar_group="family",repeat="daily",repeat_until="2027-02-15")
            january=self.store.calendar_month("attendant",2027,1,calendar_group="family")
            self.assertEqual(january["task_count"],31)
            member=january["days"][1]["tasks"][0]
            self.store.action("attendant","task_update",{"id":member["id"],"calendar_group":"work"})
            self.assertEqual(self.store.calendar_month("attendant",2027,1,calendar_group="family")["task_count"],30)
            self.assertEqual(self.store.calendar_month("attendant",2027,1,calendar_group="work")["task_count"],1)
            self.assertEqual(self.store.calendar_month("attendant",2027,2,calendar_group="family")["task_count"],15)
            self.store.action("attendant","task_delete",{"id":member["id"]})
            restored=self.store.action("attendant","task_trash_restore",{"id":member["id"]})
            self.assertEqual(restored["calendar_group"],"work")
            self.assertEqual(restored["series_id"],seed["series_id"])
            # Old template without new column must generate only default personal.
            old=self.add(all_day_date="2027-03-01",repeat="daily",repeat_until="2027-04-15")
            with self.store.db() as conn:
                template=json.loads(conn.execute("SELECT template_json FROM work_task_series WHERE id=?",
                                                (old["series_id"],)).fetchone()[0])
                template.pop("calendar_group")
                conn.execute("UPDATE work_task_series SET template_json=? WHERE id=?",
                             (json.dumps(template),old["series_id"]))
            self.assertEqual(self.store.calendar_month("attendant",2027,4,calendar_group="personal")["task_count"],15)
            self.assertEqual(self.store.calendar_month("attendant",2027,4,calendar_group="work")["task_count"],0)

    def test_checklist_progress_no_auto_completion(self):
        empty=self.add()
        self.assertEqual((empty["checklist_count"],empty["checklist_done"],empty["checklist_percent"]),(0,0,None))
        task=self.add(checklist=[{"text":"a","done":False},{"text":"b","done":True},{"text":"c","done":False}])
        self.assertEqual((task["checklist_count"],task["checklist_done"],task["checklist_percent"]),(3,1,33))
        self.store.action("attendant","task_checklist_toggle",{"id":task["id"],"index":0,"done":True})
        full=self.store.action("attendant","task_checklist_toggle",{"id":task["id"],"index":2,"done":True})
        self.assertEqual(full["checklist_percent"],100)
        self.assertEqual(full["status"],"open")
        self.assertFalse(full["completion_verified"])

    def test_completion_snapshot_actual_time_reopen_and_immutable_reschedule(self):
        with patch("worktools._now",return_value=self.now):
            task=self.add(start_at="2027-01-02T10:00:00+10:00",duration_minutes=60,category="work",calendar_group="work")
            for value in (0,-1,True,10081,"15"):
                with self.assertRaises(ValueError):
                    self.store.action("attendant","task_update",{"id":task["id"],"actual_minutes":value})
            for value in (-1,True,10081,"15"):
                with self.assertRaises(ValueError):
                    self.store.action("attendant","task_update",{"id":task["id"],"status":"done","actual_minutes":value})
            # Completion + schedule edits in one action preserve the prior plan.
            done=self.store.action("attendant","task_update",{"id":task["id"],"status":"done","actual_minutes":75,
                "start_at":"2027-01-03T10:00:00+10:00","due_at":None,"duration_minutes":90,
                "category":"home","calendar_group":"family"})
            self.assertTrue(done["completion_verified"])
            self.assertEqual(done["actual_minutes"],75)
            self.assertEqual(done["completed_due_at"],task["due_at"])
            self.assertEqual(done["completed_start_at"],task["start_at"])
            self.assertEqual(done["completed_planned_minutes"],60)
            self.assertEqual(done["completed_category"],"work")
            self.assertEqual(done["completed_calendar_group"],"work")
            self.assertEqual(done["completion_recorded_at"],self.now.isoformat(timespec="seconds"))
            self.assertNotEqual(done["due_at"],task["due_at"])
            later=self.store.action("attendant","task_update",{"id":task["id"],"actual_minutes":0,
                "all_day_date":"2027-01-04","start_at":None,"duration_minutes":None,"due_at":None})
            self.assertEqual(later["actual_minutes"],0)
            self.assertEqual(later["completed_due_at"],task["due_at"])
            self.assertIsNone(later["completed_all_day_date"])
            self.assertEqual(later["completed_category"],"work")
            reopened=self.store.action("attendant","task_update",{"id":task["id"],"status":"open"})
            self.assertFalse(reopened["completion_verified"])
            self.assertIsNone(reopened["actual_minutes"])
            self.assertIsNone(reopened["completed_planned_minutes"])
            self.assertIsNone(reopened["completed_due_at"])
        with patch("worktools._now",return_value=datetime(2027,1,5,0,0,tzinfo=timezone.utc)):
            second=self.store.action("attendant","task_update",{"id":task["id"],"status":"done"})
            self.assertTrue(second["completion_verified"])
            self.assertIsNone(second["actual_minutes"])
            self.assertEqual(second["completed_all_day_date"],"2027-01-04")
            self.assertEqual(second["completed_calendar_group"],"family")
            self.assertIsNone(second["completed_planned_minutes"])
        with self.store.db() as c:
            events=[dict(x) for x in c.execute("SELECT * FROM work_task_events WHERE task_id=? ORDER BY id",(task["id"],))]
        transitions=[json.loads(e["after_json"]) for e in events if e["after_json"]]
        self.assertTrue(any(x["completion_verified"]==1 and x["actual_minutes"]==75 for x in transitions))
        self.assertTrue(any(x["status"]=="open" and x["completion_verified"]==0 for x in transitions))
        self.assertEqual(transitions[-1]["completion_recorded_at"],"2027-01-05T00:00:00+00:00")

    def test_legacy_completion_unverified_and_old_trash_snapshot_defaults(self):
        path=Path(self.temp.name)/"legacy.sqlite3"
        with closing(sqlite3.connect(path)) as conn,conn:
            conn.execute("""CREATE TABLE work_tasks(id INTEGER PRIMARY KEY AUTOINCREMENT,agent TEXT NOT NULL,
                title TEXT NOT NULL,note TEXT NOT NULL,due_at TEXT,priority TEXT NOT NULL,status TEXT NOT NULL,
                created_at TEXT NOT NULL,updated_at TEXT NOT NULL,completed_at TEXT,assigned_by TEXT,assigned_at TEXT)""")
            conn.execute("""INSERT INTO work_tasks(agent,title,note,due_at,priority,status,created_at,updated_at)
                VALUES('attendant','Legacy','Keep me','2027-01-01T00:00:00+00:00','normal','done',
                '2026-12-01T00:00:00+00:00','2026-12-02T00:00:00+00:00')""")
        with patch("worktools._now",return_value=self.now):
            store=WorkTools(path)
            row=store.state("attendant")["tasks"][0]
            self.assertEqual(row["calendar_group"],"personal")
            self.assertFalse(row["completion_verified"])
            self.assertIsNone(row["actual_minutes"])
            self.assertIsNone(row["completed_due_at"])
            self.assertIsNone(row["completed_at"])
            actual=store.action("attendant","task_update",{"id":row["id"],"actual_minutes":20})
            self.assertEqual(actual["actual_minutes"],20)
            self.assertFalse(actual["completion_verified"])
            self.assertIsNone(actual["completed_at"]) # no invented old date
            with store.db() as c:
                events=c.execute("SELECT * FROM work_task_events ORDER BY id").fetchall()
                self.assertEqual(events[0]["kind"],"observed")
                self.assertEqual(events[0]["recorded_at"],self.now.isoformat(timespec="seconds"))
                self.assertEqual(len([e for e in events if e["kind"]=="observed"]),1)
            store.action("attendant","task_delete",{"id":row["id"]})
            with store.db() as c:
                snap=json.loads(c.execute("SELECT row_json FROM work_task_trash WHERE task_id=?",(row["id"],)).fetchone()[0])
                # Simulate archive from 1.0, before any new fields existed.
                for field in ayari_tasks.EVIDENCE_DEFAULTS:
                    snap.pop(field,None)
                c.execute("UPDATE work_task_trash SET row_json=? WHERE task_id=?",(json.dumps(snap),row["id"]))
            item=WorkTools(path).action("attendant","task_trash_restore",{"id":row["id"]})
            self.assertEqual(item["calendar_group"],"personal")
            self.assertFalse(item["completion_verified"])
            self.assertIsNone(item["actual_minutes"])
            self.assertIsNone(item["completed_due_at"])
            self.assertEqual(item["status"],"done")
            self.assertEqual(item["id"],row["id"])

    def test_assignment_scope_legacy_default_hash_and_private_evidence(self):
        key=str(uuid.uuid4())
        with patch("worktools._now",return_value=self.now):
            payload={"title":"Поручение","note":"Личный текст","assignment_key":key,"all_day_date":"2027-01-02"}
            assigned=self.store.action("elder","task_assign",payload)
            self.assertEqual(assigned["calendar_group"],"personal")
            with self.store.db() as conn:
                meta=ayari_tasks.metadata(conn,payload,None,text_validator=lambda v,*a,**k:v,
                        date_validator=lambda v:v,url_validator=lambda v:v,allow_docs=False)
                meta.pop("calendar_group")
                legacy=hashlib.sha256(ayari_tasks.encode({"title":"Поручение","note":"Личный текст",
                            "priority":"normal","metadata":meta}).encode()).hexdigest()
                digest=conn.execute("SELECT request_hash FROM work_task_assignment_keys WHERE key=?",(key,)).fetchone()[0]
                self.assertEqual(digest,legacy)
            self.assertEqual(self.store.action("elder","task_assign",dict(payload,calendar_group="personal"))["id"],assigned["id"])
            with self.assertRaises(ValueError):
                self.store.action("elder","task_assign",dict(payload,calendar_group="work"))
            with self.assertRaises(ValueError):
                self.store.action("elder","task_assign",{"title":"Запрет","actual_minutes":10})
            other=self.store.action("elder","task_assign",{"title":"Работа","calendar_group":"work"})
            self.assertEqual(other["calendar_group"],"work")
            done=self.store.action("attendant","task_update",{"id":other["id"],"status":"done","actual_minutes":10})
            self.assertEqual(done["actual_minutes"],10)
            summary=next(r for r in self.store.state("elder")["assigned_tasks"] if r["id"]==other["id"])
            self.assertEqual(summary["calendar_group"],"work")
            self.assertNotIn("actual_minutes",summary)
            self.assertNotIn("completion_verified",summary)
            self.assertNotIn("completed_due_at",summary)
            self.assertNotIn("note",summary)

    def test_event_delete_restore_purge_scope_and_group_revision(self):
        with patch("worktools._now",return_value=self.now):
            task=self.add(title="Частное название",note="Секрет заметки",all_day_date="2026-12-31",calendar_group="family")
            self.store.action("attendant","task_update",{"id":task["id"],"calendar_group":"work","all_day_date":"2027-01-02"})
            self.store.action("attendant","task_delete",{"id":task["id"]})
            self.store.action("attendant","task_trash_restore",{"id":task["id"]})
            self.store.action("elder","task_add",{"title":"Не личная задача"})
            with self.store.db() as c:
                events=[dict(r) for r in c.execute("SELECT * FROM work_task_events ORDER BY id")]
            self.assertEqual([e["kind"] for e in events],["created","updated","deleted","restored"])
            self.assertEqual(json.loads(events[1]["before_json"])["calendar_group"],"family")
            self.assertEqual(json.loads(events[1]["after_json"])["calendar_group"],"work")
            self.assertIsNone(events[2]["after_json"])
            self.assertIsNone(events[3]["before_json"])
            self.assertNotIn("Частное название",json.dumps(events,ensure_ascii=False))
            self.assertNotIn("Секрет заметки",json.dumps(events,ensure_ascii=False))
            self.store.action("attendant","task_delete",{"id":task["id"]})
            self.store.action("attendant","task_trash_purge",{"id":task["id"],"confirm":True})
            with self.store.db() as c:
                self.assertEqual(c.execute("SELECT COUNT(*) FROM work_task_events").fetchone()[0],0)
                self.assertTrue(c.execute("SELECT value FROM work_task_event_meta WHERE key='tracking_started_at'").fetchone())

    def test_cas_resize_rejects_stale_schedule_or_completion(self):
        with patch("worktools._now",return_value=self.now):
            task=self.add(start_at="2027-01-02T10:00:00+10:00",duration_minutes=30)
        expected={"id":task["id"],"expected_start_at":"2027-01-02T10:00:00+10:00",
                  "expected_duration_minutes":30,"expected_updated_at":task["updated_at"],"expected_status":"open",
                  "duration_minutes":90,"due_at":None}
        with patch("worktools._now",return_value=datetime(2027,1,1,0,0,0,500,tzinfo=timezone.utc)):
            resized=self.store.action("attendant","task_update",expected)
            self.assertEqual(resized["duration_minutes"],90)
            self.assertEqual(resized["start_at"],task["start_at"])
            with self.assertRaises(ValueError):
                self.store.action("attendant","task_update",expected)
            self.store.action("attendant","task_update",{"id":task["id"],"status":"done"})
            with self.assertRaises(ValueError):
                self.store.action("attendant","task_update",{"id":task["id"],"expected_status":"open","duration_minutes":60})
        current=self.store.state("attendant")["tasks"][0]
        self.assertEqual(current["status"],"done")
        self.assertEqual(current["duration_minutes"],90)

if __name__=="__main__":
    unittest.main()
