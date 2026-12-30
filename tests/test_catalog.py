import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
from model_catalog import parse_catalog, fetch_catalog, MODELS_ENDPOINT
from conversation import Conversations

FREE="GigaChat/GigaChat-4-708B-A41"
PAID="provider/paid"
def row(id=FREE,prompt=0,generated=0,billable=False,typ="LLM",**extra):
    return {"id":id,"context_length":1000000,"metadata":{
        "name":id,"type":typ,"provider":"cloud.ru","prompt_tokens_cost":prompt,
        "generated_tokens_cost":generated,"is_billable":billable,**extra}}
def fixture(*rows): return {"object":"list","data":list(rows)}

class CatalogTests(unittest.TestCase):
    def test_strict_fee_flags_and_nonchat(self):
        rows=parse_catalog(fixture(row(),row(PAID,prompt=2,generated=0,billable=True),
              row("unknown/missing",prompt=None),row("unknown/conflict",billable=True),
              row("unknown/boolean",prompt=False),row("unknown/nan",prompt="NaN"),
              row("embedding/x",typ="Embedding"),row("auto")))
        by={x["id"]:x for x in rows}
        self.assertEqual(rows[0]["id"],FREE)
        self.assertEqual(by[FREE]["price"],"free")
        self.assertEqual(by[PAID]["price"],"paid")
        self.assertEqual(by["unknown/conflict"]["price"],"free")
        for model in ["unknown/missing","unknown/boolean","unknown/nan"]:
            self.assertEqual(by[model]["price"],"unknown")
        self.assertFalse(by["embedding/x"]["chat"])
        self.assertFalse(by["auto"]["chat"])
        self.assertEqual(by["auto"]["price"],"router")

    def test_duplicate_and_endpoints(self):
        rows=parse_catalog(fixture(row(),row(),row("x/endpoint",typ="",endpoints=[{"method":"POST","path":"/v1/chat/completions"}]),
              row("x/notchat",endpoints=[{"method":"POST","path":"/v1/embeddings"}])))
        by={x["id"]:x for x in rows}
        self.assertEqual(by[FREE]["price"],"unknown")
        self.assertTrue(by["x/endpoint"]["chat"])
        self.assertFalse(by["x/notchat"]["chat"])
        with self.assertRaises(ValueError):parse_catalog({"data":"bad"})

    def test_catalog_request_fixed_get_and_sanitized(self):
        class Response:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def read(self,n):return json.dumps(fixture(row())).encode()
        with patch("model_catalog.urllib.request.build_opener") as op:
            op.return_value.open.return_value=Response()
            result=fetch_catalog("synthetic-key")
            req=op.return_value.open.call_args.args[0]
            self.assertEqual(req.full_url,MODELS_ENDPOINT)
            self.assertEqual(req.get_method(),"GET")
            self.assertIsNone(req.data)
            self.assertEqual(req.get_header("Authorization"),"Bearer synthetic-key")
            self.assertEqual(result["data"][0]["id"],FREE)
        with patch("model_catalog.urllib.request.build_opener") as op:
            op.return_value.open.side_effect=urllib.error.HTTPError(MODELS_ENDPOINT,401,"secret",{},None)
            with self.assertRaisesRegex(ValueError,"проверьте доступ"):fetch_catalog("synthetic-key")

    def test_free_only_stale_and_price_change(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[];payload=[fixture(row(),row(PAID,prompt=1,billable=True))]
            c=Conversations(Path(tmp)/"db",provider=lambda *x:calls.append(x) or "ok",catalog_provider=lambda k:payload[0])
            c.configure({"key":"test"})
            state=c.load_catalog()
            self.assertEqual(state["free_count"],1)
            self.assertEqual(calls,[])
            c.configure({"model":FREE,"free_only":True})
            p=c.preview("empress",{"text":"Привет"})
            self.assertEqual(p["price"],"free")
            payload[0]=fixture(row(prompt=10,billable=True))
            c.load_catalog()
            with self.assertRaises(ValueError):c.send("empress",{"request_id":p["request_id"]})
            with self.assertRaises(ValueError):c.preview("empress",{"text":"Привет"})
            self.assertFalse(calls)
            payload[0]=fixture(row());c.load_catalog()
            p=c.preview("elder",{"text":"Привет"})
            c._catalog_time-=601
            self.assertFalse(c.catalog_state()["fresh"])
            self.assertEqual(c.catalog_state()["free_count"],0)
            with self.assertRaises(ValueError):c.send("elder",{"request_id":p["request_id"]})
            c.load_catalog();p=c.preview("elder",{"text":"Привет"})
            self.assertEqual(c.send("elder",{"request_id":p["request_id"]})["status"],"complete")
            self.assertEqual(len(calls),1)
            self.assertEqual(calls[0][1],FREE)

    def test_failure_key_changes_no_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[];stack=[fixture(row())]
            def source(key):
                if not stack:raise ValueError("Каталог недоступен")
                return stack.pop(0)
            c=Conversations(Path(tmp)/"db",provider=lambda *x:calls.append(x) or "ok",catalog_provider=source)
            c.configure({"key":"first"})
            c.load_catalog()
            c.configure({"model":FREE,"free_only":True})
            c.load_catalog()
            self.assertEqual(c.catalog_state()["free_count"],0)
            self.assertFalse(c.catalog_state()["fresh"])
            with self.assertRaises(ValueError):c.preview("elder",{"text":"Привет"})
            c.configure({"key":"second"})
            self.assertTrue(c.state("elder")["free_only"])
            self.assertEqual(c.state("elder")["model"],FREE)
            self.assertNotIn("second",json.dumps(c.state("elder")))
            with self.assertRaises(ValueError):c.configure({"model":"auto","free_only":False})
            self.assertEqual(calls,[])

    def test_expired_catalog_refreshes_once_before_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            loads=[];calls=[];payload=[fixture(row())]
            def source(key):
                loads.append(key)
                return payload[0]
            c=Conversations(Path(tmp)/"db",provider=lambda *x:calls.append(x) or "ok",catalog_provider=source)
            c.configure({"key":"test"})
            c.load_catalog()
            c.configure({"model":FREE,"free_only":True})
            c._catalog_time-=601;c._catalog_attempt-=601
            p=c.preview("elder",{"text":"Привет"})
            self.assertEqual(len(loads),2)
            self.assertEqual(p["price"],"free")
            self.assertFalse(calls)
            payload[0]=fixture(row(prompt=2,billable=True),row("other/free"))
            c._catalog_time-=601;c._catalog_attempt-=601
            with self.assertRaises(ValueError):c.preview("elder",{"text":"Привет"})
            self.assertEqual(c.state("elder")["model"],FREE)
            self.assertFalse(calls)

    def test_selected_model_persists_but_key_and_catalog_do_not(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"db"
            c=Conversations(path,catalog_provider=lambda k:fixture(row()))
            c.configure({"key":"first-secret"})
            c.load_catalog()
            c.configure({"model":FREE,"free_only":True})
            another=Conversations(path,catalog_provider=lambda k:fixture(row()))
            state=another.state("elder")
            self.assertEqual(state["model"],FREE)
            self.assertTrue(state["free_only"])
            self.assertFalse(state["has_key"])
            self.assertFalse(state["catalog_fresh"])
            self.assertNotIn(b"first-secret",path.read_bytes())

    def test_public_preview_selectable_on_api_failure_with_owner_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            provider_calls=[]
            def failed(key):raise ValueError("HTTP 503")
            c=Conversations(Path(tmp)/"db",provider=lambda *x:provider_calls.append(x) or "ok",catalog_provider=failed)
            c.configure({"key":"test"})
            state=c.load_catalog()
            self.assertFalse(state["fresh"])
            self.assertEqual(state["free_count"],0)
            self.assertEqual(state["preview_count"],1)
            self.assertEqual(state["models"][0]["id"],FREE)
            self.assertEqual(state["models"][0]["price"],"public_preview")
            with self.assertRaises(ValueError):c.configure({"model":FREE,"free_only":True})
            c.configure({"model":FREE,"free_only":True,"preview_confirm":True})
            p=c.preview("elder",{"text":"Привет"})
            self.assertEqual(p["price"],"public_preview")
            self.assertFalse(provider_calls)
            self.assertEqual(c.send("elder",{"request_id":p["request_id"]})["status"],"complete")
            self.assertEqual(provider_calls[0][1],FREE)
            self.assertEqual(len(provider_calls),1)
            c._preview_confirmed_until=0
            with self.assertRaises(ValueError):c.preview("elder",{"text":"Привет"})

    def test_preview_fresh_positive_never_overridden(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload=[fixture(row(prompt=None,generated=None,billable=True))]
            c=Conversations(Path(tmp)/"db",provider=lambda *x:self.fail("must not send"),catalog_provider=lambda k:payload[0])
            c.configure({"key":"test"})
            r=c.load_catalog()
            self.assertEqual(r["preview_count"],1)
            c.configure({"model":FREE,"free_only":True,"preview_confirm":True})
            p=c.preview("elder",{"text":"Привет"})
            payload[0]=fixture(row(prompt=5,generated=0,billable=True))
            r=c.load_catalog()
            self.assertEqual(r["preview_count"],0)
            self.assertEqual(r["models"][0]["price"],"paid")
            with self.assertRaises(ValueError):c.send("elder",{"request_id":p["request_id"]})
            with self.assertRaises(ValueError):c.configure({"model":FREE,"free_only":True,"preview_confirm":True})
            payload[0]=fixture(row("another/model",prompt=1))
            self.assertEqual(c.load_catalog()["preview_count"],0)
            with self.assertRaises(ValueError):c.preview("elder",{"text":"Привет"})
            payload[0]=fixture(row())
            self.assertEqual(c.load_catalog()["free_count"],1)

    def test_preview_missing_type_and_two_zero_costs(self):
        item=row(typ="",billable=True)
        r=parse_catalog(fixture(item))[0]
        self.assertTrue(r["chat"])
        self.assertEqual(r["price"],"free")
        del item["metadata"]["is_billable"]
        self.assertEqual(parse_catalog(fixture(item))[0]["price"],"free")
