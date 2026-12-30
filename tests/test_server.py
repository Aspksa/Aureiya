import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from server import create_server


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = create_server(Path(self.temp.name) / "db.sqlite3",
                                    provider=lambda key, model, msgs: "Проверенный ответ",
                                    catalog_provider=lambda key: {"data":[{"id":"demo/free","metadata":{"type":"LLM","prompt_tokens_cost":0,"generated_tokens_cost":0,"is_billable":False}}]})
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.token = self.get("/api/session")["data"]["csrf"]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()
        self.temp.cleanup()

    def get(self, path, headers=None):
        with urlopen(Request(self.url + path, headers=headers or {}), timeout=5) as res:
            return json.load(res)

    def post(self, path, data, token=None):
        req = Request(self.url+path, data=json.dumps(data).encode(), headers={
            "Content-Type": "application/json",
            "X-CSRF-Token": self.token if token is None else token})
        with urlopen(req, timeout=5) as res:
            return json.load(res)

    def test_state_and_memory_isolation(self):
        state = self.get("/api/state?agent=elder")["data"]
        self.assertEqual(state["agent"], "elder")
        self.assertEqual(set(state["roles"]), {"empress","elder","younger","attendant"})
        self.post("/api/memory/add", {"agent":"elder","kind":"fact","title":"Секрет","text":"локальный факт"})
        self.assertTrue(self.get("/api/state?agent=elder")["data"]["memory"]["records"])
        self.assertFalse(self.get("/api/state?agent=younger")["data"]["memory"]["records"])

    def test_host_csrf_and_static(self):
        with self.assertRaises(HTTPError) as err:
            self.get("/api/session", {"Host":"example.com"})
        self.assertEqual(err.exception.code, 403)
        with self.assertRaises(HTTPError) as err:
            self.post("/api/memory/add", {"agent":"elder"}, token="bad")
        self.assertEqual(err.exception.code, 403)
        with self.assertRaises(HTTPError) as err:
            self.get("/server.py")
        self.assertEqual(err.exception.code, 404)
        with urlopen(self.url+"/", timeout=5) as res:
            self.assertIn("frame-ancestors 'none'", res.headers["Content-Security-Policy"])
            self.assertIn(b"Aureiya", res.read())

    def test_real_http_chat_mock_provider(self):
        self.post("/api/chat/configure", {"key":"test-only", "model":"mock/free"})
        p=self.post("/api/chat/preview", {"agent":"elder","text":"Проверка","mode":"direct","history":False})["data"]
        result=self.post("/api/chat/send", {"agent":"elder","request_id":p["request_id"]})["data"]
        self.assertEqual(result["status"],"complete")
        self.assertEqual(result["answer"],"Проверенный ответ")
        again=self.post("/api/chat/send", {"agent":"elder","request_id":p["request_id"]})["data"]
        self.assertEqual(again["answer"],result["answer"])
        state=self.get("/api/state?agent=elder")["data"]
        self.assertTrue(state["memory"]["records"])
        self.assertNotIn("test-only",json.dumps(state,ensure_ascii=False))
        self.assertFalse(self.get("/api/state?agent=younger")["data"]["conversation"]["messages"])

    def test_council_evidence_and_scoped_exchange(self):
        self.post("/api/chat/configure", {"key":"test-only", "model":"mock/free"})
        preview=self.post("/api/chat/preview",{"agent":"empress","text":"Сверьте план","mode":"council","agents":["elder","younger"]})["data"]
        self.assertEqual(preview["call_count"],3)
        result=self.post("/api/chat/send",{"agent":"empress","request_id":preview["request_id"]})["data"]
        self.assertEqual(result["status"],"complete")
        self.assertEqual([r["agent"] for r in result["reports"]],["elder","younger"])
        elder=self.get("/api/state?agent=elder")["data"]
        younger=self.get("/api/state?agent=younger")["data"]
        self.assertFalse(elder["conversation"]["messages"])
        self.assertEqual(len(elder["memory"]["records"]),1)
        self.assertEqual(len(younger["memory"]["records"]),1)
        evidence=elder["memory"]["records"][0]
        lesson=self.post("/api/memory/review",{"agent":"elder","source_id":evidence["id"],"method":"Проверять исходные условия","outcome":"helped","rating":5})["data"]
        self.post("/api/memory/share",{"agent":"elder","id":lesson["id"],"recipients":["younger"]})
        shared=self.get("/api/state?agent=younger")["data"]["memory"]["shared"]
        self.assertEqual(shared[0]["method"],"Проверять исходные условия")
        self.assertNotIn("source_id", shared[0])
        self.assertFalse(self.get("/api/state?agent=empress")["data"]["memory"]["shared"])
        self.post("/api/memory/revoke",{"agent":"elder","kind":"share","id":lesson["id"]})
        self.assertFalse(self.get("/api/state?agent=younger")["data"]["memory"]["shared"])

    def test_revoked_context_blocks_send(self):
        self.post("/api/chat/configure", {"key":"test-only", "model":"mock/free"})
        rec=self.post("/api/memory/add",{"agent":"elder","kind":"fact","title":"Факт","text":"Старый текст"})["data"]
        refs=["r:"+rec["id"]]
        with self.assertRaises(HTTPError) as err:
            self.post("/api/chat/preview",{"agent":"younger","text":"Вопрос","context":"Факт: Старый текст","context_refs":refs})
        self.assertEqual(err.exception.code,400)
        p=self.post("/api/chat/preview",{"agent":"elder","text":"Вопрос","context":"Факт: Старый текст","context_refs":refs})["data"]
        self.post("/api/memory/revoke",{"agent":"elder","kind":"record","id":rec["id"]})
        with self.assertRaises(HTTPError) as err:
            self.post("/api/chat/send",{"agent":"elder","request_id":p["request_id"]})
        self.assertEqual(err.exception.code,400)
        self.assertFalse(self.get("/api/state?agent=elder")["data"]["conversation"]["requests"])

    def test_catalog_http_api_no_prompt_and_free_guard(self):
        self.post("/api/chat/configure", {"key":"test-only"})
        r=self.post("/api/chat/catalog",{})["data"]
        self.assertEqual(r["free_count"],1)
        self.assertNotIn("test-only",json.dumps(r))
        with self.assertRaises(HTTPError) as err:
            self.post("/api/chat/catalog",{"text":"private"})
        self.assertEqual(err.exception.code,400)
        self.post("/api/chat/configure",{"model":"demo/free","free_only":True})
        p=self.post("/api/chat/preview",{"agent":"elder","text":"Тест"})["data"]
        self.assertEqual(p["price"],"free")
        self.assertTrue(p["free_only"])

    def test_chat_view_does_not_transfer_full_memory(self):
        record=self.post("/api/memory/add",{"agent":"elder","kind":"archive","title":"Большая запись","text":"НЕ_ПЕРЕДАВАТЬ_ВСЁ"*500})["data"]
        chat=self.get("/api/state?agent=elder&view=chat")["data"]
        self.assertNotIn("records",chat["memory"])
        self.assertNotIn("НЕ_ПЕРЕДАВАТЬ_ВСЁ",json.dumps(chat,ensure_ascii=False))
        self.assertEqual(chat["memory"]["counts"]["archive"],1)
        page=self.post("/api/memory/browse",{"agent":"elder","category":"all","limit":15})["data"]
        self.assertEqual(page["total"],1)
        self.assertLessEqual(len(page["items"][0]["excerpt"]),280)
        full=self.post("/api/memory/detail",{"agent":"elder","type":"record","id":record["id"]})["data"]
        self.assertEqual(full["text"],"НЕ_ПЕРЕДАВАТЬ_ВСЁ"*500)
        with self.assertRaises(HTTPError):
            self.post("/api/memory/detail",{"agent":"younger","type":"record","id":record["id"]})

    def test_catalog_cache_diagnostics_and_exact_space_id(self):
        cached=self.post("/api/chat/catalog/state",{})["data"]
        self.assertGreater(cached["public_count"],90)
        self.assertFalse(cached["fresh"])
        c=self.post("/api/chat/catalog",{})["data"]
        self.assertEqual(c["diagnostics"]["returned_count"],1)
        self.assertEqual(c["diagnostics"]["unique_count"],1)
        model="deepseek-ai/DeepSeek-V4.1-Flash Latest"
        self.post("/api/chat/configure",{"model":model,"free_only":False})
        self.assertEqual(self.get("/api/state?agent=elder&view=chat")["data"]["conversation"]["model"],model)

    def test_attendant_chat_memory_and_calendar_authority(self):
        self.post("/api/chat/configure",{"key":"test-only","model":"mock/free"})
        with self.assertRaises(HTTPError) as err:
            self.post("/api/chat/preview",{"agent":"attendant","text":"Доброе утро"})
        self.assertEqual(err.exception.code,400)
        state=self.get("/api/state?agent=attendant&view=chat")["data"]
        self.assertEqual(state["view"],"tools")
        self.assertNotIn("messages",state["conversation"])
        self.assertFalse(self.get("/api/state?agent=attendant")["data"]["memory"]["records"])
        self.assertFalse(self.get("/api/state?agent=elder")["data"]["memory"]["records"])
        assigned=self.post("/api/tools/action",{"agent":"elder","action":"task_assign","title":"Подготовить завтрак","note":"Личное поручение","due_at":"2026-12-30T09:00:00+10:00","priority":"high"})["data"]
        self.assertEqual(assigned["assigned_by"],"elder")
        own=self.get("/api/state?agent=attendant&view=tools")["data"]["tools"]
        self.assertEqual(own["tasks"][0]["title"],"Подготовить завтрак")
        self.assertEqual(own["tasks"][0]["assigned_by"],"elder")
        other=self.get("/api/state?agent=younger&view=tools")["data"]["tools"]
        self.assertFalse(other["assigned_tasks"])
        calendar=self.post("/api/tools/action",{"agent":"attendant","action":"calendar","start_date":"2026-12-28","offset_minutes":600})["data"]
        self.assertTrue(any(t["title"]=="Подготовить завтрак" for day in calendar["days"] for t in day["tasks"]))
        with self.assertRaises(HTTPError):self.post("/api/tools/action",{"agent":"younger","action":"calendar","start_date":"2026-12-28"})
        self.post("/api/tools/action",{"agent":"attendant","action":"task_update","id":assigned["id"],"status":"done"})
        elder=self.get("/api/state?agent=elder&view=tools")["data"]["tools"]
        self.assertEqual(elder["assigned_tasks"][0]["status"],"done")
        self.assertNotIn("note",elder["assigned_tasks"][0])


if __name__ == "__main__":
    unittest.main()
