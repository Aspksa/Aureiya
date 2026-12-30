import io
import json
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from conversation import Conversations, MAX_ANSWER, parse_sse, cloud_stream_provider


def frame(delta=None, finish=None):
    return ("data: "+json.dumps({"choices":[{"index":0,"delta":delta or {}, "finish_reason":finish}]},ensure_ascii=False)+"\r\n\r\n").encode()


DONE=b"data: [DONE]\n\n"


class Chunked:
    def __init__(self,*blocks):
        self.blocks=iter(blocks)
    def read1(self,n):
        return next(self.blocks,b"")


class SseParsingTests(unittest.TestCase):
    def test_fragmented_utf8_and_reasoning_excluded(self):
        val=b": comment\n\n"+frame({"role":"assistant"})+frame({"reasoning_content":"скрыто"})+frame({"content":"Привет, "})+frame({"content":"хозяин!"})+frame(finish="stop")+b'data: {"choices":[],"usage":{"total_tokens":12}}\n\n'+DONE
        chunks=[val[i:i+1] for i in range(len(val))]
        received=[]
        self.assertEqual(parse_sse(Chunked(*chunks),received.append),"Привет, хозяин!")
        self.assertEqual(received,["Привет, ","хозяин!"])

    def test_done_or_stop_clean_eof(self):
        for terminal in (DONE, frame(finish="stop")):
            with self.subTest(terminal=terminal):
                self.assertEqual(parse_sse(io.BytesIO(frame({"content":"Да"})+terminal),lambda _:None),"Да")

    def test_incomplete_stream_not_success(self):
        for tail in (b"",b"data: [DONE]",frame(finish="length")+DONE,frame(finish="content_filter")+DONE,
                     b"data: {bad}\n\n",b'data: {"error":{"message":"secret"}}\n\n', frame({"tool_calls":[{}]})+DONE):
            with self.subTest(tail=tail):
                chunks=[]
                with self.assertRaises((ValueError,TypeError)):
                    parse_sse(io.BytesIO(frame({"content":"Часть"})+tail),chunks.append)
                self.assertEqual(chunks,["Часть"])

    def test_long_stream_and_deadline(self):
        with self.assertRaises(ValueError):
            parse_sse(io.BytesIO(frame({"content":"x"*(MAX_ANSWER+1)})+DONE),lambda _:None)
        with self.assertRaises(TimeoutError):
            parse_sse(io.BytesIO(DONE),lambda _:None,time.monotonic()-1)

    def test_content_not_string_empty_answer_not_complete(self):
        for delta in ({"content":["wrong"]},{"reasoning_content":"Не ответ"},{"content":"\\u0000".replace("\\u0000","\0")}):
            with self.subTest(delta=delta):
                with self.assertRaises(ValueError):
                    parse_sse(io.BytesIO(frame(delta)+DONE),lambda _:None)

    def test_complete_json_single_response_and_no_retry(self):
        opener=MagicMock()
        response=opener.open.return_value.__enter__.return_value
        response.headers.get_content_type.return_value="application/json"
        response.read.return_value=json.dumps({"choices":[{"index":0,"message":{"content":"Готово"},"finish_reason":"stop"}]},ensure_ascii=False).encode()
        received=[]
        with patch("conversation.urllib.request.build_opener",return_value=opener):
            self.assertEqual(cloud_stream_provider("secret","test",[],received.append),"Готово")
        self.assertEqual(received,["Готово"])
        self.assertEqual(opener.open.call_count,1)

    def test_non_stream_invalid_response_no_retry(self):
        opener=MagicMock()
        response=opener.open.return_value.__enter__.return_value
        response.headers.get_content_type.return_value="application/json"
        response.read.return_value=b'{"error":{"message":"secret"}}'
        with patch("conversation.urllib.request.build_opener",return_value=opener):
            with self.assertRaises(ValueError):
                cloud_stream_provider("secret","test",[],lambda _:None)
        self.assertEqual(opener.open.call_count,1)


class StreamProgressTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.path=Path(self.temp.name)/"db.sqlite"
        self.env=patch.dict(os.environ,{"AUREIYA_CLOUD_KEY":"","AUREIYA_CLOUD_MODEL":""})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def make(self,provider):
        chat=Conversations(self.path,stream_provider=provider)
        chat.configure({"key":"mock-key","model":"provider/model"})
        return chat

    def test_live_progress_and_duplicate_private(self):
        entered=threading.Event()
        release=threading.Event()
        calls=[]
        result=[]
        def provider(key,model,messages,on_text):
            calls.append(1)
            on_text("Первый ")
            entered.set()
            if not release.wait(5):
                raise TimeoutError
            on_text("текст")
            return "Первый текст"
        chat=self.make(provider)
        p=chat.preview("elder",{"text":"Привет"})
        rid=p["request_id"]
        self.assertEqual(chat.progress("elder",rid)["status"],"ready")
        with self.assertRaises(ValueError):
            chat.progress("younger",rid)
        t=threading.Thread(target=lambda:result.append(chat.send("elder",{"request_id":rid})))
        t.start()
        try:
            self.assertTrue(entered.wait(5))
            progress=chat.progress("elder",rid)
            self.assertEqual(progress["status"],"pending")
            self.assertEqual(progress["stage"],"direct")
            self.assertEqual(progress["active_agent"],"elder")
            self.assertEqual(progress["partial_text"],"Первый ")
            self.assertEqual(progress["answer"],"")
            self.assertEqual(progress["evidence"],[])
            self.assertEqual(chat.send("elder",{"request_id":rid})["status"],"pending")
            with self.assertRaises(ValueError):
                chat.progress("younger",rid)
        finally:
            release.set()
            t.join(5)
        self.assertEqual(len(calls),1)
        self.assertEqual(result[0]["status"],"complete")
        self.assertEqual(result[0]["answer"],"Первый текст")
        self.assertEqual(chat.progress("elder",rid)["partial_text"],"")
        self.assertEqual(chat.progress("elder",rid)["stage"],"finished")
        self.assertEqual(chat.send("elder",{"request_id":rid}),result[0])

    def test_failed_stream_partial_persists_not_evidence(self):
        calls=[]
        def provider(key,model,messages,on_text):
            calls.append(1)
            on_text("Неполный")
            raise TimeoutError("secret")
        chat=self.make(provider)
        p=chat.preview("empress",{"text":"Тест"})
        rid=p["request_id"]
        r=chat.send("empress",{"request_id":rid})
        self.assertEqual(r["status"],"unknown")
        self.assertEqual(r["answer"],"")
        self.assertEqual(r["partial_text"],"Неполный")
        self.assertEqual(r["interrupted_agent"],"empress")
        self.assertEqual(r["evidence"],[])
        self.assertNotIn("secret",str(r))
        self.assertEqual(len(chat.state("empress")["messages"]),1)
        restarted=Conversations(self.path,stream_provider=provider)
        self.assertEqual(restarted.progress("empress",rid),r)
        self.assertEqual(restarted.send("empress",{"request_id":rid}),r)
        self.assertEqual(len(calls),1)

    def test_council_reports_then_partial_synthesis(self):
        calls=[]
        entered=threading.Event()
        release=threading.Event()
        results=[]
        def provider(key,model,messages,on_text):
            calls.append(messages)
            if len(calls)<3:
                answer="Доклад "+str(len(calls))
                on_text(answer)
                return answer
            on_text("Итог пока ")
            entered.set()
            if not release.wait(5):
                raise TimeoutError
            raise IOError("connection reset")
        chat=self.make(provider)
        p=chat.preview("empress",{"text":"Сравни","mode":"council","agents":["elder","younger"]})
        rid=p["request_id"]
        t=threading.Thread(target=lambda:results.append(chat.send("empress",{"request_id":rid})))
        t.start()
        try:
            self.assertTrue(entered.wait(5))
            state=chat.progress("empress",rid)
            self.assertEqual(state["stage"],"synthesis")
            self.assertEqual(state["active_agent"],"empress")
            self.assertEqual(state["partial_text"],"Итог пока ")
            self.assertEqual([x["content"] for x in state["reports"]],["Доклад 1","Доклад 2"])
            self.assertNotIn("Доклад 1",str(calls[1]))
            self.assertIn("Доклад 1",str(calls[2]))
        finally:
            release.set()
            t.join(5)
        self.assertEqual(results[0]["status"],"unknown")
        self.assertEqual(len(results[0]["evidence"]),2)
        self.assertEqual(len(calls),3)
        self.assertEqual(len(chat.state("empress")["messages"]),1)

    def test_mismatch_and_old_database_migration(self):
        # A previous-version schema must migrate without losing prior answers.
        db=sqlite3.connect(self.path)
        try:
            db.execute("CREATE TABLE aureiya_requests(id TEXT PRIMARY KEY, agent TEXT NOT NULL, model TEXT NOT NULL, mode TEXT NOT NULL, question TEXT NOT NULL, status TEXT NOT NULL, answer TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)")
            db.execute("INSERT INTO aureiya_requests VALUES('old','elder','model','direct','Вопрос','complete','Ответ','','2026-01-01')")
            db.commit()
        finally:
            db.close()
        def bad(key,model,messages,on_text):
            on_text("Часть")
            return "Несоответствующий итог"
        chat=self.make(bad)
        self.assertEqual(chat.progress("elder","old")["answer"],"Ответ")
        p=chat.preview("elder",{"text":"Тест"})
        r=chat.send("elder",{"request_id":p["request_id"]})
        self.assertEqual(r["status"],"unknown")
        self.assertEqual(r["partial_text"],"Часть")
        self.assertEqual(r["evidence"],[])


if __name__=="__main__":
    unittest.main()
