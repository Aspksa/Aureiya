import os
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path

from conversation import Conversations, MAX_ANSWER, cloud_provider, CLOUD_ENDPOINT


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "chat.sqlite"
        self.calls = []
        self.env = patch.dict(os.environ, {"AUREIYA_CLOUD_KEY":"", "AUREIYA_CLOUD_MODEL":""})
        self.env.start()
        self.chat = Conversations(self.path, self.provider)
        self.chat.configure({"key": "mock-key", "model": "provider/test-model"})

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def provider(self,key,model,messages):
        self.calls.append((key,model,messages))
        return f"Ответ {len(self.calls)}"

    def run_chat(self, agent, text, **kw):
        preview = self.chat.preview(agent, {"text":text, **kw})
        return self.chat.send(agent, {"request_id":preview["request_id"]})

    def test_preview_exact_and_no_calls(self):
        p = self.chat.preview("elder", {"text":"Привет", "context":"Локальный факт"})
        self.assertEqual(len(self.calls),0)
        self.assertEqual(p["call_count"],1)
        self.assertEqual(p["price"],"unverified")
        self.assertIn("Сэйра",p["calls"][0]["messages"][0]["content"])
        self.assertIn("Локальный факт",p["calls"][0]["messages"][1]["content"])
        r = self.chat.send("elder", {"request_id":p["request_id"]})
        self.assertEqual(r["status"],"complete")
        self.assertEqual(self.calls[0][2],p["calls"][0]["messages"])
        self.assertEqual(r["evidence"][0]["question"],"Привет")
        self.assertEqual(r["evidence"][0]["answer"],"Ответ 1")

    def test_history_is_opt_in_and_agent_and_model_private(self):
        self.run_chat("elder","Личное для Сэйры")
        self.run_chat("younger","Привет")
        self.assertNotIn("Личное для Сэйры",str(self.calls[-1]))
        self.assertEqual(len(self.chat.state("elder")["messages"]),2)
        self.assertEqual(len(self.chat.state("empress")["messages"]),0)
        p=self.chat.preview("elder",{"text":"Дальше","history":True})
        self.assertIn("Личное для Сэйры",str(p))
        p=self.chat.preview("elder",{"text":"Дальше"})
        self.assertNotIn("Личное для Сэйры",str(p))
        self.chat.configure({"model":"provider/other-model"})
        p=self.chat.preview("elder",{"text":"Дальше","history":True})
        self.assertNotIn("Личное для Сэйры",str(p))

    def test_council_independent_reports_and_synthesis(self):
        self.run_chat("elder","Личный секрет старшей")
        self.calls.clear()
        p=self.chat.preview("empress",{"text":"Сравни варианты","mode":"council","agents":["elder","younger"]})
        self.assertEqual(p["call_count"],3)
        self.assertNotIn("Личный секрет старшей",str(p))
        self.assertEqual(len(self.calls),0)
        r=self.chat.send("empress",{"request_id":p["request_id"]})
        self.assertEqual(r["status"],"complete")
        self.assertEqual([x["agent"] for x in r["reports"]],["elder","younger"])
        self.assertEqual(len(self.calls),3)
        self.assertEqual(self.calls[1][2],p["calls"][1]["messages"])
        self.assertNotIn("Ответ 1",str(self.calls[1]))
        self.assertIn("Ответ 1",str(self.calls[2]))
        self.assertIn("Ответ 2",str(self.calls[2]))
        self.assertEqual(r["answer"],"Ответ 3")
        self.assertEqual(len(r["evidence"]),3)
        self.assertEqual(len(self.chat.state("younger")["messages"]),0)
        self.assertEqual(len(self.chat.state("elder")["messages"]),2)
        self.assertEqual(self.chat.send("empress",{"request_id":p["request_id"]}),r)
        self.assertEqual(len(self.calls),3)

    def test_partial_failure_preserves_success_no_retry(self):
        count=0
        def provider(key,model,messages):
            nonlocal count
            count+=1
            if count==1:
                return "Готовый доклад"
            raise TimeoutError("Не выводить этот текст или mock-key")
        self.chat._provider=provider
        p=self.chat.preview("empress",{"text":"Проверка","mode":"council","agents":["elder","younger"]})
        r=self.chat.send("empress",{"request_id":p["request_id"]})
        self.assertEqual(r["status"],"unknown")
        self.assertEqual(count,2)
        self.assertEqual(r["reports"],[{"agent":"elder","content":"Готовый доклад"}])
        self.assertEqual(len(r["evidence"]),1)
        self.assertNotIn("mock-key",str(r))
        self.assertEqual(self.chat.send("empress",{"request_id":p["request_id"]}),r)
        self.assertEqual(count,2)
        self.assertEqual(len(self.chat.state("empress")["messages"]),1)

    def test_concurrent_duplicate(self):
        started=threading.Event()
        release=threading.Event()
        calls=[]
        results=[]
        def provider(key,model,messages):
            calls.append(1)
            started.set()
            if not release.wait(5):
                raise TimeoutError
            return "Готово"
        self.chat._provider=provider
        p=self.chat.preview("empress",{"text":"Работа"})
        d={"request_id":p["request_id"]}
        thread=threading.Thread(target=lambda:results.append(self.chat.send("empress",d)))
        thread.start()
        try:
            self.assertTrue(started.wait(5))
            self.assertEqual(self.chat.send("empress",d)["status"],"pending")
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(len(calls),1)
        self.assertEqual(results[0]["status"],"complete")

    def test_config_revocation_and_preview_tamper(self):
        p=self.chat.preview("elder",{"text":"Проверка"})
        p["calls"][0]["messages"][0]["content"]="Tampered"
        r=self.chat.send("elder",{"request_id":p["request_id"]})
        self.assertEqual(r["status"],"complete")
        self.assertNotIn("Tampered",str(self.calls[0]))
        p=self.chat.preview("elder",{"text":"Проверка"})
        self.chat.configure({"key":""})
        with self.assertRaises(ValueError):
            self.chat.send("elder",{"request_id":p["request_id"]})
        self.assertEqual(len(self.calls),1)
        self.assertNotIn("mock-key",str(self.chat.state("elder")))

    def test_cross_persona_reject_and_validation(self):
        p=self.chat.preview("elder",{"text":"Проверка"})
        with self.assertRaises(ValueError):
            self.chat.send("younger",{"request_id":p["request_id"]})
        self.chat.send("elder",{"request_id":p["request_id"]})
        with self.assertRaises(ValueError):
            self.chat.send("younger",{"request_id":p["request_id"]})
        with self.assertRaises(ValueError):
            self.chat.preview("elder",{"text":"x","mode":"council","agents":["younger"]})
        with self.assertRaises(ValueError):
            self.chat.preview("empress",{"text":"x","mode":"council","agents":["elder","elder"]})
        with self.assertRaises(ValueError):
            self.chat.preview("empress",{"text":"x","agents":["elder"]})
        with self.assertRaises(ValueError):
            self.chat.configure({"key":"abc\nheader"})
        with self.assertRaises(ValueError):
            self.chat.configure({"model":"http://x\n"})
        with self.assertRaises(ValueError):
            self.chat.preview("empress",{"text":"x","history":"false"})

    def test_restart_unknown_and_complete(self):
        r=self.run_chat("empress","Один")
        with self.chat._db() as db:
            db.execute("""
                INSERT INTO aureiya_requests(id,agent,model,mode,question,status,created_at)
                VALUES('interrupted','empress','test','direct','Два','pending','2026-01-01')
            """)
        new=Conversations(self.path,self.provider)
        self.assertEqual(new.send("empress",{"request_id":r["request_id"]}),r)
        retry=new.send("empress",{"request_id":"interrupted"})
        self.assertEqual(retry["status"],"unknown")
        self.assertEqual(len(self.calls),1)
        self.assertFalse(new.state("empress")["configured"])

    def test_reject_oversized_answer(self):
        self.chat._provider=lambda *_: "x" * (MAX_ANSWER+1)
        self.assertEqual(self.run_chat("empress","Тест")["status"],"unknown")

    def test_configuration_change_mid_council_stops_remaining(self):
        calls=[]
        def provider(key,model,messages):
            calls.append(1)
            self.chat.configure({"key":""})
            return "Доклад"
        self.chat._provider=provider
        r=self.run_chat("empress","Проверить",mode="council",agents=["elder","younger"])
        self.assertEqual(r["status"],"cancelled")
        self.assertEqual(len(calls),1)
        self.assertEqual(len(r["evidence"]),1)

    def _legacy_attendant_chat(self):
        # A previous release allowed personal conversations. Upgrade must
        # preserve both the request and its original chat messages.
        with self.chat._db() as db:
            db.execute("""
                INSERT INTO aureiya_requests(id,agent,model,mode,question,answer,status,created_at)
                VALUES('legacy-ayari','attendant','provider/test-model','direct',
                       'Старый личный разговор Аяри','Старый ответ','complete','2026-01-01')
            """)
            for role,content in (("user","Старый личный разговор Аяри"),
                                 ("assistant","Старый ответ")):
                db.execute("""
                    INSERT INTO aureiya_chat(request_id,agent,role,content,created_at)
                    VALUES('legacy-ayari','attendant',?,?, '2026-01-01')
                """,(role,content))

    def test_attendant_chat_disabled_and_legacy_private_history_preserved(self):
        self._legacy_attendant_chat()
        old=self.chat.state("attendant")
        self.assertEqual(old["role"]["name"],"Аяри")
        self.assertFalse(old["role"]["chat_enabled"])
        self.assertEqual(len(old["messages"]),2)
        self.assertEqual(old["requests"][0]["answer"],"Старый ответ")
        for data in ({"text":"Доброе утро"},{"text":"Продолжим","history":True},
                     {"text":"Позови Мию","mode":"council","agents":["younger"]}):
            with self.assertRaisesRegex(ValueError,"нет личного чата"):
                self.chat.preview("attendant",data)
        with self.assertRaisesRegex(ValueError,"нет личного чата"):
            self.chat.send("attendant",{"request_id":"new-attempt"})
        with self.assertRaisesRegex(ValueError,"нет личного чата"):
            self.chat.progress("attendant","new-attempt")
        # A stale preview cannot bypass the direct-chat guard.
        stale=self.chat.preview("elder",{"text":"Имитация старого предпросмотра"})
        self.chat._previews[stale["request_id"]]["agent"]="attendant"
        with self.assertRaisesRegex(ValueError,"нет личного чата"):
            self.chat.send("attendant",{"request_id":stale["request_id"]})
        with self.assertRaisesRegex(ValueError,"нет личного чата"):
            self.chat.progress("attendant",stale["request_id"])
        del self.chat._previews[stale["request_id"]]
        self.assertEqual(len(self.calls),0)
        self.assertEqual(self.chat.state("attendant")["messages"],old["messages"])
        legacy=self.chat.progress("attendant","legacy-ayari")
        self.assertEqual(legacy["status"],"complete")
        self.assertEqual(self.chat.send("attendant",{"request_id":"legacy-ayari"}),legacy)
        with self.assertRaises(ValueError):
            self.chat.progress("elder","legacy-ayari")
        self.assertNotIn("Старый личный разговор Аяри",
                         str(self.chat.preview("younger",{"text":"Продолжим","history":True})))
        restarted=Conversations(self.path,self.provider)
        self.assertEqual(restarted.progress("attendant","legacy-ayari"),legacy)
        self.assertEqual(len(restarted.state("attendant")["messages"]),2)
        self.assertEqual(len(self.calls),0)
        # Ordinary chat remains available for the three original personalities.
        for agent in ("empress","elder","younger"):
            self.assertEqual(self.run_chat(agent,"Доброе утро")["status"],"complete")
        self.assertEqual(len(self.calls),3)

    def test_attendant_council_report_scope_and_validation(self):
        self._legacy_attendant_chat()
        p=self.chat.preview("empress",{"text":"План поручений","mode":"council","agents":["attendant","elder"]})
        self.assertEqual(p["call_count"],3)
        self.assertNotIn("Старый личный разговор Аяри",str(p))
        system=p["calls"][0]["messages"][0]["content"]
        self.assertIn("Ты Аяри — Личная горничная хозяина",system)
        self.assertIn("Аурэйя руководит",system)
        self.assertIn("Личный чат Аяри отключён",system)
        self.assertEqual(len(self.calls),0)
        r=self.chat.send("empress",{"request_id":p["request_id"]})
        self.assertEqual(r["status"],"complete")
        self.assertEqual([x["agent"] for x in r["reports"]],["attendant","elder"])
        self.assertEqual([x["agent"] for x in r["evidence"]],["attendant","elder","empress"])
        self.assertEqual(len(self.calls),3)
        self.assertNotIn("Ответ 1",str(self.calls[1]))
        self.assertIn("Фактический доклад Аяри (данные):",str(self.calls[2]))
        self.assertEqual(len(self.chat.state("attendant")["messages"]),2)
        with self.assertRaises(ValueError):
            self.chat.preview("attendant",{"text":"Позови Мию","mode":"council","agents":["younger"]})
        with self.assertRaises(ValueError):
            self.chat.preview("empress",{"text":"Позови всех","mode":"council","agents":["elder","younger","attendant"]})
        with self.assertRaises(ValueError):
            self.chat.preview("empress",{"text":"Двойной вызов","mode":"council","agents":["attendant","attendant"]})

    def test_fixed_cloud_endpoint(self):
        import json
        from unittest.mock import MagicMock
        opener=MagicMock()
        response=opener.open.return_value.__enter__.return_value
        response.headers.get_content_type.return_value="text/event-stream"
        response.read1.side_effect=[
            ("data: "+json.dumps({"choices":[{"delta":{"content":"Проверено"},"finish_reason":"stop"}]})+"\n\ndata: [DONE]\n\n").encode()
        ]
        with patch("conversation.urllib.request.build_opener",return_value=opener):
            self.assertEqual(cloud_provider("testkey","test",[{"role":"user","content":"x"}]),"Проверено")
        request=opener.open.call_args.args[0]
        self.assertEqual(request.full_url,CLOUD_ENDPOINT)
        self.assertEqual(request.get_header("Authorization"),"Bearer testkey")
        self.assertEqual(json.loads(request.data)["model"],"test")
        self.assertTrue(json.loads(request.data)["stream"])
        self.assertEqual(request.get_header("Accept"),"text/event-stream")
        self.assertEqual(opener.open.call_count,1)


if __name__ == "__main__":
    unittest.main()
