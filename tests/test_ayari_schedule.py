"""Owner-defined schedule: private local SQLite, no inferred working hours."""
import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from worktools import WorkTools
from ayari_schedule import PersonalSchedule
from unittest.mock import patch


class PersonalScheduleTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"db.sqlite3"
        self.tools=WorkTools(self.path)
        self.now=datetime(2026,12,30,18,tzinfo=timezone.utc) # 31 Dec UTC+10
        self.schedule=PersonalSchedule(self.path,lambda:self.now)

    def tearDown(self):
        self.temp.cleanup()

    def call(self,action,**kw):
        return self.schedule.action("attendant",action,kw)

    def task(self,title,**kw):
        return self.tools.action("attendant","task_add",{"title":title,**kw})

    def template(self):
        return {str(i):[{"start":"09:00","end":"17:00"}] if i<5 else [] for i in range(7)}

    def test_unset_and_explicit_off_and_persistence(self):
        initial=self.call("schedule_get")
        self.assertFalse(initial["configured"])
        self.assertEqual(initial["today"],"2026-12-31")
        self.assertIsNone(initial["day"]["capacity_minutes"])
        data=self.call("schedule_weekly",weekly=self.template())
        self.assertEqual(data["day"]["capacity_minutes"],480)
        reload=PersonalSchedule(self.path,lambda:self.now)
        weekend=reload.action("attendant","schedule_get",{"date":"2027-01-02"})
        self.assertEqual(weekend["selected_day"]["capacity_minutes"],0)
        self.assertTrue(weekend["selected_day"]["configured"])
        self.call("schedule_weekly",weekly=None)
        self.assertIsNone(self.call("schedule_get")["day"]["capacity_minutes"])

    def test_override_overnight_atomic_and_leave_precedence(self):
        self.call("schedule_weekly",weekly=self.template())
        result=self.call("schedule_override",date="2027-01-01",
                         intervals=[{"start":"22:00","end":"24:00"}],
                         next_intervals=[{"start":"00:00","end":"06:00"}])
        self.assertEqual(result["day"]["capacity_minutes"],120)
        self.assertEqual(self.call("schedule_get",date="2027-01-02")["day"]["capacity_minutes"],360)
        with self.assertRaises(ValueError):
            self.call("schedule_override",date="2027-01-01",intervals=[],
                      next_intervals=[{"start":"10:00","end":"02:00"}])
        self.assertEqual(self.call("schedule_get",date="2027-01-01")["day"]["capacity_minutes"],120)
        leave=self.call("schedule_leave_add",start_date="2027-01-01",end_date="2027-01-02",kind="vacation")
        self.assertEqual(leave["day"]["capacity_minutes"],0)
        self.assertEqual(leave["day"]["leave_kind"],"vacation")
        with self.assertRaises(ValueError):
            self.call("schedule_leave_add",start_date="2027-01-02",end_date="2027-01-03",kind="sick")
        self.call("schedule_leave_remove",id=leave["leaves"][0]["id"])
        self.assertEqual(self.call("schedule_get",date="2027-01-02")["day"]["capacity_minutes"],360)
        self.call("schedule_override",date="2027-01-02",intervals=None)
        self.assertEqual(self.call("schedule_get",date="2027-01-02")["day"]["source"],"weekly")

    def test_year_overlap_and_spanning_and_separate_dates(self):
        self.call("schedule_weekly",weekly=self.template())
        self.call("schedule_override",date="2027-01-01",intervals=[{"start":"09:00","end":"13:00"}])
        self.task("A",start_at="2027-01-01T10:00:00+10:00",duration_minutes=180)
        self.task("B",start_at="2027-01-01T12:00:00+10:00",duration_minutes=180)
        self.task("Overnight",start_at="2026-12-31T23:00:00+10:00",duration_minutes=180)
        self.task("Whole day",all_day_date="2027-01-01")
        self.task("Deadline",due_at="2027-01-01T19:00:00+10:00")
        self.tools.action("elder","task_add",{"title":"PRIVATE ELDER","due_at":"2027-01-01T19:00:00+10:00"})
        year=self.call("schedule_year",year=2027)
        day=year["days"][0]
        self.assertFalse(year["truncated"])
        self.assertEqual(day["capacity_minutes"],240)
        self.assertEqual(day["planned_minutes"],420) # 00–02 and 10–15, no overlap double count
        self.assertEqual(day["overload_minutes"],180)
        self.assertEqual(day["outside_minutes"],240)
        self.assertEqual(day["scheduled_count"],3)
        self.assertEqual(day["deadline_count"],1)
        self.assertEqual(day["all_day_count"],1)
        self.assertEqual(day["status"],"overload")
        self.assertNotIn("PRIVATE ELDER",json.dumps(year))
        self.assertEqual(len(year["days"]),365)

    def test_unknown_capacity_and_explicit_leave(self):
        self.task("One",start_at="2027-01-01T10:00:00+10:00",duration_minutes=120)
        year=self.call("schedule_year",year=2027)
        self.assertIsNone(year["days"][0]["capacity_minutes"])
        self.assertIsNone(year["days"][0]["overload_minutes"])
        self.assertEqual(year["days"][0]["planned_minutes"],120)
        self.call("schedule_leave_add",start_date="2027-01-01",end_date="2027-01-01",kind="sick")
        day=self.call("schedule_year",year=2027)["days"][0]
        self.assertEqual(day["capacity_minutes"],0)
        self.assertEqual(day["overload_minutes"],120)

    def test_upcoming_paged_cross_midnight_and_recurrence(self):
        self.task("Span",start_at="2026-12-30T23:00:00+10:00",duration_minutes=180)
        self.task("Daily",all_day_date="2026-12-31",repeat="daily",repeat_until="2027-01-04")
        self.task("Later",all_day_date="2027-01-14")
        first=self.call("schedule_upcoming",days=7,limit=2)
        self.assertEqual(first["total"],6)
        self.assertEqual(first["counts"],{"scheduled":1,"deadline":0,"all_day":5})
        self.assertTrue(first["has_more"])
        self.assertIn("Span",[t["title"] for t in first["tasks"]])
        self.assertEqual(self.call("schedule_upcoming",days=7,offset=2)["total"],6)
        self.assertEqual(self.call("schedule_upcoming",days=14)["total"],6)
        self.assertEqual(self.call("schedule_upcoming",days=30)["total"],7)
        with patch("ayari_schedule.expand_series",return_value={"pending":True,"generated":500}):
            self.assertTrue(self.call("schedule_year",year=2027)["truncated"])
            self.assertTrue(self.call("schedule_upcoming",days=7)["recurrence_pending"])

    def test_saved_history_not_planned_and_group_filter(self):
        self.call("schedule_weekly",weekly=self.template())
        done=self.task("Finished",start_at="2027-01-01T10:00:00+10:00",duration_minutes=120,
                       calendar_group="work")
        self.tools.action("attendant","task_update",{"id":done["id"],"status":"done"})
        self.task("Work",start_at="2027-01-01T12:00:00+10:00",duration_minutes=180,
                  calendar_group="work")
        self.task("Family",all_day_date="2027-01-01",calendar_group="family")
        result=self.call("schedule_year",year=2027,calendar_group="work")
        day=result["days"][0]
        self.assertEqual(day["task_count"],2)
        self.assertEqual(day["done_count"],1)
        self.assertEqual(day["active_count"],1)
        self.assertEqual(day["planned_minutes"],180)
        separate=self.call("schedule_upcoming",days=7,calendar_group="family")
        self.assertEqual(separate["total"],1)
        self.assertEqual(separate["tasks"][0]["calendar_group"],"family")

    def test_application_route_scope_and_utc10(self):
        from server import Application
        app=Application(self.path)
        result=app.route("/api/ayari/action",{"agent":"attendant","action":"schedule_get","date":"2027-01-01"})
        self.assertEqual(result["selected_day"]["date"],"2027-01-01")
        with self.assertRaises(ValueError):
            app.route("/api/ayari/action",{"agent":"elder","action":"schedule_get"})

    def test_strict_scope_and_invalid_inputs(self):
        for action,args in (("schedule_get",{}),("schedule_year",{"year":2027}),
                            ("schedule_weekly",{"weekly":self.template()})):
            with self.assertRaises(ValueError):
                self.schedule.action("elder",action,args)
        with self.assertRaises(ValueError):
            self.call("schedule_leave_add",start_date="2027-01-01",end_date="2027-01-02",
                      kind="sick",medical_notes="private")
        with self.assertRaises(ValueError):
            self.call("schedule_weekly",weekly={"0":[]})
        with self.assertRaises(ValueError):
            self.call("schedule_override",date="2027-01-01",
                      intervals=[{"start":"09:00","end":"11:00"},{"start":"10:00","end":"12:00"}])


if __name__=="__main__":
    unittest.main()
