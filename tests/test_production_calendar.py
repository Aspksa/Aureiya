"""Verified federal 2027 reference and actual local calendar views."""
import calendar
import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

from production_calendar import day_info, period_summary, SOURCE_URL, RESOLUTION_URL
from worktools import WorkTools


class ProductionCalendarTests(unittest.TestCase):
    def test_year_month_reference_totals(self):
        annual=period_summary(date(2027,1,1),date(2027,12,31))
        self.assertTrue(annual["verified"])
        self.assertEqual((annual["calendar_days"],annual["working_days"],annual["rest_days"],
                          annual["shortened_days"],annual["hours_40"]),(365,247,118,4,1972))
        self.assertEqual(annual["source_url"],SOURCE_URL)
        self.assertEqual(annual["resolution_url"],RESOLUTION_URL)
        self.assertIn("не определяют личные",annual["note"])
        expected=[(15,16,120),(19,9,151),(22,9,176),(22,8,175),(19,12,152),
                  (21,9,167),(22,9,176),(22,9,176),(22,8,176),(21,10,168),
                  (20,10,159),(22,9,176)]
        for m,totals in enumerate(expected,1):
            month=period_summary(date(2027,m,1),date(2027,m,calendar.monthrange(2027,m)[1]))
            self.assertEqual((month["working_days"],month["rest_days"],month["hours_40"]),totals)

    def test_holidays_transfers_and_shortened_working_days(self):
        for day in [*range(1,9)]:
            row=day_info(date(2027,1,day))
            self.assertEqual(row["status"],"holiday")
            self.assertFalse(row["working"])
        for month,day in ((2,23),(3,8),(5,1),(5,9),(6,12),(11,4)):
            self.assertEqual(day_info(date(2027,month,day))["status"],"holiday")
        for month,day,origin in ((2,22,"2027-02-20"),(5,3,"2027-05-01"),
                                 (5,10,"2027-05-09"),(6,14,"2027-06-12"),
                                 (11,5,"2027-01-02"),(12,31,"2027-01-03")):
            item=day_info(date(2027,month,day))
            self.assertEqual(item["status"],"transfer")
            self.assertEqual(item["transfer_from"],origin)
            self.assertEqual(item["hours_40"],0)
            self.assertFalse(item["working"])
            old=day_info(date.fromisoformat(origin))
            self.assertEqual(old["transfer_to"],date(2027,month,day).isoformat())
        for month,day in ((2,20),(4,30),(6,11),(11,3)):
            item=day_info(date(2027,month,day))
            self.assertEqual(item["status"],"short")
            self.assertEqual(item["hours_40"],7)
            self.assertTrue(item["working"])
        self.assertEqual(day_info(date(2027,2,20))["transfer_to"],"2027-02-22")
        self.assertEqual(day_info(date(2027,2,21))["status"],"weekend")
        self.assertEqual(day_info(date(2027,2,19))["status"],"work")
        self.assertEqual(day_info(date(2027,2,19))["hours_40"],8)

    def test_unverified_year_and_mixed_period_neutral(self):
        for d in (date(2026,12,31),date(2028,1,1),date(2028,1,3)):
            item=day_info(d)
            self.assertEqual(item["status"],"unknown")
            self.assertFalse(item["verified"])
            self.assertIsNone(item["working"])
            self.assertIsNone(item["hours_40"])
        mixed=period_summary(date(2026,12,28),date(2027,1,3))
        self.assertFalse(mixed["verified"])
        self.assertIsNone(mixed["working_days"])
        self.assertIsNone(mixed["hours_40"])
        self.assertEqual(mixed["calendar_days"],7)
        with self.assertRaises(ValueError):
            period_summary(date(2027,1,2),date(2027,1,1))
        with self.assertRaises(ValueError):
            period_summary(date(2026,1,1),date(2027,12,31))


class ExtendedCalendarTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=WorkTools(Path(self.temp.name)/"db.sqlite3")
        self.now=datetime(2026,12,31,15,0,tzinfo=timezone.utc) # 01.01.2027 01:00 local
    def tearDown(self):
        self.temp.cleanup()

    def test_week_transition_and_month_year_actual_scoped_counts(self):
        with patch("worktools._now",return_value=self.now):
            # UTC boundary immediately preceding 2027 in owner's timezone.
            last_2026=self.store.action("attendant","task_add",{
                "title":"Прошлый год","due_at":"2026-12-31T13:59:59Z"})
            first_2027=self.store.action("attendant","task_add",{
                "title":"Новая личная задача","note":"Личный текст","due_at":"2026-12-31T14:00:00Z"})
            assigned=self.store.action("elder","task_assign",{
                "title":"Поручение Сэйры","note":"Приватная записка","due_at":"2027-01-31T23:59:59+10:00"})
            feb=self.store.action("attendant","task_add",{"title":"Февраль","due_at":"2027-01-31T14:00:00Z"})
            done=self.store.action("attendant","task_update",{"id":assigned["id"],"status":"done"})
            cancelled=self.store.action("attendant","task_add",{"title":"Отмена","due_at":"2027-01-02T10:00:00+10:00"})
            self.store.action("attendant","task_update",{"id":cancelled["id"],"status":"cancelled"})
            undated=self.store.action("attendant","task_add",{"title":"Без срока"})
            self.store.action("empress","task_add",{"title":"НЕ ЧУЖОЕ ПОРУЧЕНИЕ","due_at":"2027-01-01T10:00:00+10:00"})
            week=self.store.action("attendant","calendar",{"start_date":"2026-12-29"})
            by_day={d["date"]:d for d in week["days"]}
            self.assertEqual(by_day["2026-12-30"]["production"]["status"],"unknown")
            self.assertEqual(by_day["2027-01-01"]["production"]["status"],"holiday")
            self.assertFalse(week["production"]["verified"])
            self.assertEqual(week["today"],"2027-01-01")
            month=self.store.action("attendant","calendar_month",{"year":2027,"month":1})
            self.assertEqual(month["view"],"month")
            self.assertEqual((month["year"],month["month"]),(2027,1))
            self.assertEqual(month["start_date"],"2027-01-01")
            self.assertEqual(month["end_date"],"2027-01-31")
            self.assertEqual(len(month["days"]),31)
            self.assertEqual(month["task_count"],3)
            self.assertEqual(month["active_count"],1)
            self.assertEqual(month["done_count"],1)
            self.assertEqual(month["cancelled_count"],1)
            self.assertEqual(month["days"][0]["count"],1)
            self.assertEqual(month["days"][0]["tasks"][0]["id"],first_2027["id"])
            self.assertEqual(month["days"][-1]["tasks"][0]["id"],assigned["id"])
            self.assertEqual(month["days"][-1]["tasks"][0]["status"],"done")
            self.assertEqual(month["production"]["working_days"],15)
            self.assertEqual(month["production"]["hours_40"],120)
            self.assertEqual([x["id"] for x in month["undated"]],[undated["id"]])
            self.assertEqual({x["id"] for x in month["overdue"]},{last_2026["id"],first_2027["id"]})
            self.assertNotIn("НЕ ЧУЖОЕ ПОРУЧЕНИЕ",json.dumps(month,ensure_ascii=False))
            year=self.store.action("attendant","calendar_year",{"year":2027})
            self.assertEqual(year["view"],"year")
            self.assertEqual(len(year["months"]),12)
            self.assertEqual(year["task_count"],4)
            self.assertEqual(year["active_count"],2)
            self.assertEqual(year["done_count"],1)
            self.assertEqual(year["cancelled_count"],1)
            self.assertEqual(year["production"]["hours_40"],1972)
            self.assertEqual(year["months"][0]["task_count"],3)
            self.assertEqual(year["months"][1]["task_count"],1)
            self.assertEqual(year["months"][1]["days"][0]["count"],1)
            self.assertEqual(year["undated_count"],1)
            self.assertEqual(year["overdue_count"],2)
            # Counts only: no notes, titles, IDs or details stored in year view.
            self.assertNotIn("Личный текст",json.dumps(year,ensure_ascii=False))
            self.assertNotIn("Поручение Сэйры",json.dumps(year,ensure_ascii=False))
            self.assertNotIn("tasks",year["months"][0]["days"][0])
            self.assertNotIn("undated",year)
            self.assertEqual(self.store.action("attendant","calendar_month",{})["month"],1)
            self.assertEqual(self.store.action("attendant","calendar_year",{})["year"],2027)
            prior=self.store.calendar_month("attendant",2026,12)
            self.assertEqual(prior["task_count"],1)
            self.assertFalse(prior["production"]["verified"])
            # Same UTC boundary is still in December in UTC-10.
            negative=self.store.calendar_month("attendant",2026,12,-600)
            self.assertEqual(negative["task_count"],2)
            self.assertEqual(negative["today"],"2026-12-31")

    def test_month_limits_keep_exact_counts_and_year_counts_only(self):
        with patch("worktools.CALENDAR_MONTH_DAY_LIMIT",2),patch("worktools.CALENDAR_MONTH_TOTAL_LIMIT",3):
            for d,n in ((1,4),(2,3),(3,2)):
                for i in range(n):
                    self.store.action("attendant","task_add",{"title":f"T{d}-{i}","due_at":f"2027-01-{d:02}T01:00:00Z"})
            month=self.store.calendar_month("attendant",2027,1)
            self.assertTrue(month["truncated"])
            self.assertEqual(month["task_count"],9)
            self.assertEqual([d["count"] for d in month["days"][:3]],[4,3,2])
            self.assertEqual([len(d["tasks"]) for d in month["days"][:3]],[2,1,0])
            self.assertTrue(all(d["truncated"] for d in month["days"][:3]))
            year=self.store.calendar_year("attendant",2027)
            self.assertEqual(year["task_count"],9)
            self.assertFalse(year["truncated"])
            self.assertEqual([d["count"] for d in year["months"][0]["days"][:3]],[4,3,2])

    def test_leap_year_and_permissions_validation(self):
        month=self.store.calendar_month("attendant",2028,2)
        self.assertEqual(len(month["days"]),29)
        self.assertIsNone(month["production"]["working_days"])
        self.assertTrue(all(d["production"]["status"]=="unknown" for d in month["days"]))
        year=self.store.calendar_year("attendant",2028)
        self.assertEqual(sum(len(m["days"]) for m in year["months"]),366)
        self.assertIsNone(year["production"]["hours_40"])
        for agent in ("empress","elder","younger"):
            for action in ("calendar_month","calendar_year"):
                with self.assertRaises(ValueError):
                    self.store.action(agent,action,{"year":2027})
        for action,args in (("calendar_month",{"year":True,"month":1}),
                            ("calendar_month",{"year":2027,"month":13}),
                            ("calendar_month",{"year":2027,"month":"1"}),
                            ("calendar_month",{"year":2027,"month":0}),
                            ("calendar_year",{"year":2201}),
                            ("calendar_year",{"year":"2027"}),
                            ("calendar_year",{"year":2027,"month":1}),
                            ("calendar_year",{"year":2027,"offset_minutes":841})):
            with self.subTest(action=action,args=args):
                with self.assertRaises(ValueError):
                    self.store.action("attendant",action,args)


if __name__=="__main__":
    unittest.main()
