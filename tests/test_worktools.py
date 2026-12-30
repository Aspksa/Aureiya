import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs,urlsplit

from worktools import WorkTools, _NoRedirect, NETWORK_LIMIT

class WorkToolsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"test.sqlite3"
        self.store=WorkTools(self.path)
    def tearDown(self):
        self.temp.cleanup()

    def test_archive_is_private_and_durable(self):
        item=self.store.action("elder","document_add",{"name":"Заметка.md","text":"Секретные заметки.\nВторая строка"})
        self.assertEqual(self.store.state("elder")["documents"][0]["id"],item["id"])
        self.assertNotIn("text",self.store.state("elder")["documents"][0])
        for agent in ("empress","younger"):
            self.assertEqual(self.store.state(agent)["documents"],[])
            for action in ("document_read","document_summary","document_delete"):
                with self.assertRaises(ValueError):
                    self.store.action(agent,action,{"id":item["id"]})
        new=WorkTools(self.path)
        self.assertEqual(new.action("elder","document_read",{"id":item["id"]})["text"],"Секретные заметки.\nВторая строка")
        new.action("elder","document_delete",{"id":item["id"]})
        self.assertEqual(self.store.state("elder")["documents"],[])

    def test_document_limits_csv_and_summary(self):
        for name,text in (("../x.txt","test"),("x.pdf","x"),("x.txt","x"*48001),("x.csv","h\n"+("x\n"*1001))):
            with self.assertRaises(ValueError):
                self.store.action("elder","document_add",{"name":name,"text":text})
        result=self.store.action("elder","document_add",{"name":"Сумма.csv","text":"Дата;Расход;Сумма\n1;10,5;12\n2;2,5;=cmd()\n3;;NaN"})
        info=self.store.action("elder","document_summary",{"id":result["id"]})
        self.assertEqual(info["rows"],3)
        self.assertEqual(info["numeric"][1]["sum"],"13.0")
        self.assertEqual(info["numeric"][1]["blank"],1)
        self.assertEqual(info["numeric"][2]["non_numeric"],2)
        self.assertEqual(info["numeric"][2]["count"],1)

    def test_due_and_private_metadata(self):
        past=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        future=(datetime.now(timezone.utc)+timedelta(days=3)).isoformat()
        first=self.store.action("elder","task_add",{"title":"Частное дело","note":"Личный текст","due_at":past,"priority":"high"})
        second=self.store.action("elder","task_add",{"title":"Другое дело","due_at":future})
        self.assertTrue(first["overdue"])
        self.assertFalse(second["overdue"])
        self.assertEqual(self.store.state("elder")["reminders"]["overdue"],1)
        for agent in ("empress","younger"):
            outside=self.store.state(agent)
            self.assertEqual(outside["tasks"],[])
            self.assertNotIn("Частное дело",json.dumps(outside,ensure_ascii=False))
            with self.assertRaises(ValueError):
                self.store.action(agent,"task_update",{"id":first["id"],"status":"done"})
        stats=self.store.state("empress")["overview"]
        self.assertEqual(next(s for s in stats if s["agent"]=="elder")["open"],2)
        self.store.action("elder","task_update",{"id":first["id"],"status":"done"})
        self.assertEqual(self.store.state("elder")["reminders"]["overdue"],0)
        report=self.store.action("elder","report",{"period":"evening"})
        self.assertEqual(report["completed_today"],1)
        self.assertIn("Другое дело",report["text"])
        self.assertNotIn("Личный текст",report["text"])
        report=self.store.report("empress","morning")
        self.assertNotIn("Другое дело",report["text"])
        self.assertIn("Сэйра: 1 открыто",report["text"])

    def test_validation(self):
        for data in ({"title":"x","due_at":"2026-12-30T12:00"},
                     {"title":"x","priority":"urgent"},
                     {"title":False},{"title":"x","note":None}):
            with self.assertRaises(ValueError):
                self.store.action("elder","task_add",data)
        with self.assertRaises(ValueError):
            self.store.action("no","task_add",{"title":"x"})
        with self.assertRaises(ValueError):
            self.store.action("elder","report",{"period":"wrong"})

    def test_search_only_queries_fixed_servers_and_saves_explicitly(self):
        payloads=[
            {"query":{"search":[{"pageid":1,"title":"Наука","snippet":"<b>Наука</b> и техника","timestamp":"2026"}]}},
            {"message":{"items":[{"title":["Исследование"],"URL":"https://doi.org/10.0000/x","published":{"date-parts":[[2026,1]]}}]}},
            {"items":[{"full_name":"foo/bar","description":"Код","html_url":"https://github.com/foo/bar","updated_at":"2026"}]},
            {"articles":[{"title":"Новость","url":"https://example.com/news","seendate":"20261230","domain":"example.com"}]}
        ]
        for source,payload,host,qparam in zip(("wikipedia","crossref","github","news"),payloads,
            ("ru.wikipedia.org","api.crossref.org","api.github.com","api.gdeltproject.org"),
            ("srsearch","query","q","query")):
            with patch.object(WorkTools,"_network",return_value=payload) as network:
                result=self.store.search_public("Новая технология",source)
                self.assertEqual(len(result),1)
                self.assertFalse(result[0]["verified"])
                u=urlsplit(network.call_args.args[0])
                self.assertEqual(u.hostname,host)
                self.assertEqual(parse_qs(u.query)[qparam],["Новая технология"])
                self.assertEqual(self.store.state("younger")["findings"],[])
        last=result[0]
        self.store.action("younger","finding_add",last)
        self.assertEqual(self.store.state("younger")["findings"][0]["url"],"https://example.com/news")
        self.assertEqual(self.store.state("elder")["findings"],[])
        with self.assertRaises(ValueError):
            self.store.action("younger","finding_add",last|{"url":"javascript:alert(1)"})
        with self.assertRaises(ValueError):
            self.store.search_public("query","https://example.com")

    def test_search_drops_unsafe_malformed_results_and_never_redirects(self):
        with patch.object(WorkTools,"_network",return_value={"items":[
                {"full_name":"attack","html_url":"javascript:alert(1)"},
                {"full_name":"bad","html_url":"https://user:pass@github.com/x"},
                {"full_name":None,"html_url":"https://github.com/y"},
                {"full_name":"good","html_url":"https://github.com/z"}]}):
            results=self.store.search_public("q","github")
            self.assertEqual([x["title"] for x in results],["good"])
        for source,payload in (("github",{"message":"limit"}),("wikipedia",{"query":None}),("crossref",{"message":"error"}),("news",{"error":"unavailable"})):
            with patch.object(WorkTools,"_network",return_value=payload):
                with self.assertRaises(ValueError):
                    self.store.search_public("q",source)
        with self.assertRaises(ValueError):
            self.store._network("https://example.com/a")
        import urllib.request,urllib.error
        with self.assertRaises(urllib.error.HTTPError):
            _NoRedirect().redirect_request(urllib.request.Request("https://api.github.com"),None,302,"",{},"https://other.example")

    def test_local_project_review_uses_exact_owned_quotes(self):
        body=("# План\nTODO: Добавить тесты\nПока не реализовано сохранение отчета\n"
              "Требуется Python 3.10\nИсследовать расход токенов\n"
              + "x"*500+" FIXME: проверка импорта после запуска")
        item=self.store.action("younger","document_add",{"name":"README.md","text":body})
        result=self.store.action("younger","project_review",{"id":item["id"]})
        self.assertEqual(result["status"],"signals")
        self.assertEqual({s["category"] for s in result["suggestions"]},
                         {"todo","limitation","environment","research"})
        for signal in result["suggestions"]:
            self.assertIn(signal["quote"],body.splitlines()[signal["line"]-1])
            self.assertLessEqual(len(signal["quote"]),260)
            self.assertTrue(signal["idea"])
        self.assertIn("FIXME",result["suggestions"][-1]["quote"])
        self.assertIn("не проверялись",result["note"])
        with self.assertRaises(ValueError):
            self.store.action("empress","project_review",{"id":item["id"]})
        elder=self.store.action("elder","document_add",{"name":"notes.txt","text":"TODO: x"})
        with self.assertRaises(ValueError):
            self.store.action("elder","project_review",{"id":elder["id"]})
        plain=self.store.action("younger","document_add",{"name":"notes.txt","text":"Описание проекта без задач."})
        empty=self.store.action("younger","project_review",{"id":plain["id"]})
        self.assertEqual(empty["status"],"none")
        self.assertEqual(empty["suggestions"],[])
        self.assertIn("не доказывает",empty["note"])

    def test_report_availability_actual_data_and_time_only(self):
        morning=datetime(2026,12,30,0,0,tzinfo=timezone.utc)  # 10:00 local
        evening=datetime(2026,12,30,7,30,tzinfo=timezone.utc) # 17:30 local
        with patch("worktools._now",return_value=morning):
            self.assertFalse(self.store.state("elder")["report_availability"]["morning"])
            self.store.action("elder","task_add",{"title":"Утреннее дело"})
            availability=self.store.state("elder")["report_availability"]
            self.assertTrue(availability["morning"])
            self.assertFalse(availability["evening"])
            self.assertTrue(availability["draft_only"])
        with patch("worktools._now",return_value=evening):
            availability=self.store.state("elder")["report_availability"]
            self.assertTrue(availability["evening"])
            self.assertFalse(availability["morning"])
            self.assertFalse(self.store.state("younger")["report_availability"]["evening"])

    def test_network_limit(self):
        from unittest.mock import MagicMock
        opener=MagicMock()
        response=opener.open.return_value.__enter__.return_value
        response.read.return_value=b"x"*(NETWORK_LIMIT+1)
        with patch("worktools.urllib.request.build_opener",return_value=opener):
            with self.assertRaisesRegex(ValueError,"слишком велик"):
                self.store.search_public("q","github")
            self.assertEqual(response.read.call_args.args[0],NETWORK_LIMIT+1)

if __name__=="__main__":
    unittest.main()
