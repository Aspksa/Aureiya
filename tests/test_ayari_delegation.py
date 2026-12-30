import os
import tempfile
import unittest
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ayari_delegation import delegation_preview, parse_delegation, command_body
from worktools import WorkTools


NOW=datetime(2026,12,30,4,tzinfo=timezone.utc)


class DelegationTests(unittest.TestCase):
    def proposal(self,text,agent="empress"):
        return parse_delegation(agent,text,now=NOW)

    def test_exact_time_and_source_note(self):
        for text in (
            "Поручи Аяри подготовить отчёт завтра в 17:00",
            "Поручи Аяри завтра в 17:00 подготовить отчёт",
            "Аяри, запланируй подготовить отчёт на 31.12.2026 в 17:00",
        ):
            with self.subTest(text=text):
                p=self.proposal(text)
                self.assertEqual(p["title"],"подготовить отчёт")
                self.assertIn("17:00",p["note"])
                self.assertEqual(p["date"],"2026-12-31")
                self.assertEqual(p["time"],"17:00")
                self.assertEqual(datetime.fromisoformat(p["due_at"]),
                                 datetime(2026,12,31,7,tzinfo=timezone.utc))
                self.assertIsNone(p["all_day_date"])
                self.assertEqual(str(uuid.UUID(p["assignment_key"])),p["assignment_key"])

    def test_date_only_and_no_deadline(self):
        p=self.proposal("Аяри, добавь дело: подготовить отчёт завтра","younger")
        self.assertEqual(p["title"],"подготовить отчёт")
        self.assertEqual(p["all_day_date"],"2026-12-31")
        self.assertIsNone(p["time"])
        self.assertIsNone(p["due_at"])
        p=self.proposal("Аяри, подготовь отчёт завтра","elder")
        self.assertEqual(p["title"],"подготовь отчёт")
        self.assertEqual(p["all_day_date"],"2026-12-31")
        p=self.proposal("Поручи Аяри, проверить документ","elder")
        self.assertEqual(p["title"],"проверить документ")
        self.assertIsNone(p["date"])
        self.assertIsNone(p["due_at"])
        self.assertIsNone(p["all_day_date"])

    def test_uncertain_deadlines_preserve_original(self):
        for body in ("сделать сегодня и завтра", "оформить отчёт через две недели",
                     "проверить документ 31.02.2027 в 17:00",
                     "отчёт в 17:00", "отчёт за 12.01.2027",
                     "завтра в 15:00 проверить даты на 12.01.2027"):
            with self.subTest(body=body):
                p=self.proposal("Поручи Аяри "+body)
                self.assertTrue(p["warning"])
                self.assertIsNone(p["due_at"])
                self.assertIsNone(p["all_day_date"])
                self.assertEqual(p["note"],body)

    def test_noncommands_not_intercepted(self):
        for text in (
            "Как Аяри ведёт календарь?", "Аяри, как дела?",
            "Поручи Аяри отчёт?", "Поручи Аяри если будет время",
            "Поручи Аяри например сделать доклад",
            "Если понадобится, поручи Аяри проверить документ",
            "«Поручи Аяри подготовить отчёт»", "> Поручи Аяри сделать",
            "Модель ответила: Аяри, добавь задачу",
            "```Поручи Аяри отчёт```", "Поручи Аяри ```пример```",
            "Аяри, расскажи историю", "Можешь поручить Аяри подготовить отчёт?",
        ):
            with self.subTest(text=text):
                self.assertIsNone(command_body(text))
                self.assertEqual(self.proposal(text),{"matched":False})

    def test_role_validation_and_note_preservation_limit(self):
        for agent in ("attendant","unknown",None,[]):
            with self.assertRaises(ValueError):
                self.proposal("Поручи Аяри сделать",agent)
        with self.assertRaises(ValueError):
            delegation_preview("empress",{"text":"Поручи Аяри сделать","assigned_by":"elder"})
        with self.assertRaises(ValueError):
            self.proposal("Поручи Аяри "+("x"*2001))
        long="подготовить "+("x"*300)
        p=self.proposal("Поручи Аяри "+long)
        self.assertLessEqual(len(p["title"]),200)
        self.assertEqual(p["note"],long)

    def test_preview_has_no_side_effect_and_commit_is_real(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=WorkTools(Path(tmp)/"delegation.sqlite")
            p=self.proposal("Поручи Аяри подготовить отчёт завтра","elder")
            self.assertEqual(store.state("attendant")["tasks"],[])
            self.assertEqual(store.state("elder")["assigned_tasks"],[])
            payload={"action":"task_assign","title":p["title"],"note":p["note"],
                     "due_at":p["due_at"],"all_day_date":p["all_day_date"],
                     "priority":p["priority"],"assignment_key":p["assignment_key"]}
            item=store.action("elder","task_assign",payload)
            self.assertEqual(item["assigned_by"],"elder")
            self.assertEqual(item["all_day_date"],"2026-12-31")
            self.assertEqual(store.action("elder","task_assign",payload)["id"],item["id"])
            self.assertEqual(len(store.state("attendant")["tasks"]),1)
            self.assertEqual(len(store.state("elder")["assigned_tasks"]),1)
            self.assertEqual(store.state("younger")["assigned_tasks"],[])
            reopened=WorkTools(Path(tmp)/"delegation.sqlite")
            self.assertEqual(reopened.action("elder","task_assign",payload)["id"],item["id"])
            self.assertEqual(len(reopened.state("attendant")["tasks"]),1)


if __name__=="__main__":
    unittest.main()
