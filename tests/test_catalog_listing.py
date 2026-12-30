import json
import unittest
from unittest.mock import patch
import urllib.error
from model_catalog import (parse_catalog,parse_catalog_details,public_catalog_candidates,
                           PUBLIC_CATALOG,PREVIEW_MODEL,preview_candidate,fetch_catalog,ID_RE,LIMIT)

def row(id,typ=None,endpoints=None,prompt=0,generated=0,**extra):
    metadata={"prompt_tokens_cost":prompt,"generated_tokens_cost":generated,**extra}
    if typ is not None:
        metadata["type"]=typ
    if endpoints is not None:
        metadata["endpoints"]=endpoints
    return {"id":id,"object":"model","metadata":metadata}

def listing(*rows): return {"object":"list","data":list(rows)}

class CatalogListingTests(unittest.TestCase):
    def test_exact_ids_counts_unknown_and_duplicates(self):
        alias="deepseek-ai/DeepSeek-V4.1-Flash Latest"
        payload=listing(
            row(alias,"LLM"),row("deepseek-ai/DeepSeek-V4.1-Flash-Latest","LLM"),
            row("unknown/model","future_type"),row("embedding/model","embedder"),
            row("provider/Auto","LLM"),row("duplicate/model","LLM"),
            row("duplicate/model","Embedding"),None,{"id":"unsafe\nvalue"},
            row("Mixed/Exact@1214~candidate","text_generation"))
        rows,d=parse_catalog_details(payload)
        by={r["id"]:r for r in rows}
        self.assertIn(alias,by)
        self.assertIn("deepseek-ai/DeepSeek-V4.1-Flash-Latest",by)
        self.assertIn("Mixed/Exact@1214~candidate",by)
        self.assertEqual(d["returned_count"],10)
        self.assertEqual(d["unique_count"],7)
        self.assertEqual(d["invalid_count"],2)
        self.assertEqual(d["duplicate_count"],1)
        self.assertEqual(d["duplicate_ids"],["duplicate/model"])
        self.assertEqual(d["chat_count"],3)
        self.assertEqual(d["unknown_chat_count"],2)
        self.assertEqual(d["nonchat_count"],1)
        self.assertEqual(d["router_count"],1)
        self.assertFalse(d["complete_verified"])
        self.assertFalse(d["pagination_documented"])
        self.assertFalse(by["unknown/model"]["chat"])
        self.assertEqual(by["unknown/model"]["price"],"unknown")
        self.assertEqual(by["duplicate/model"]["chat_status"],"unknown")
        self.assertIsNone(by["duplicate/model"]["prompt_cost"])
        self.assertEqual(by["provider/Auto"]["price"],"router")
        self.assertTrue(all(r["available"] and r["source"]=="api" for r in rows))
        self.assertFalse(ID_RE.fullmatch(" bad"))
        self.assertFalse(ID_RE.fullmatch("bad "))
        self.assertFalse(ID_RE.fullmatch("bad\tmodel"))
        self.assertEqual(rows,parse_catalog(payload))

    def test_uris_types_and_specialists(self):
        rows=parse_catalog(listing(
            row("partner/chat","new_type",[{"method":"post","uri":"https://foundation-models.api.cloud.ru/v1/chat/completions"}]),
            row("partner/path","Chat Completion",[{"method":" POST ","path":"chat/completions/"}]),
            row("partner/unknown","future_type",[{"method":"POST","uri":"https://foundation-models.api.cloud.ru/v1/messages"}]),
            row("partner/guard","guard",[{"method":"POST","path":"/v1/chat/completions"}]),
            row("deepseek-ai/DeepSeek-OCR-2","image+text-to-text",[{"method":"POST","path":"/v1/chat/completions"}]),
            row("partner/audio","audio-to-text"),
            row("partner/ambiguous","LLM",[{"method":"POST","uri":"/v1/chat/completions","path":"/v1/embeddings"}]),
            row("partner/empty","large_language_model"),
            row("partner/get","LLM",[{"method":"GET","uri":"/v1/chat/completions"}]),
            row("partner/notllm","not-llm")))
        by={x["id"]:x for x in rows}
        for model in ("partner/chat","partner/path","partner/empty"):
            self.assertEqual(by[model]["chat_status"],"chat")
            self.assertEqual(by[model]["price"],"free")
        for model in ("partner/unknown","partner/ambiguous","partner/get","partner/notllm"):
            self.assertEqual(by[model]["chat_status"],"unknown")
            self.assertNotEqual(by[model]["price"],"free")
        for model in ("partner/guard","deepseek-ai/DeepSeek-OCR-2","partner/audio"):
            self.assertEqual(by[model]["chat_status"],"nonchat")
            self.assertFalse(by[model]["chat"])

    def test_strict_positive_zero_and_malformed_prices(self):
        rows=parse_catalog(listing(
            row("free/model","LLM",prompt="0.000",generated=0.0),
            row("paid/model","LLM",prompt=None,generated="0.1"),
            row("unknown/missing","LLM",prompt=None),row("unknown/bool","LLM",prompt=False),
            row("unknown/underscore","LLM",prompt="0_0"),
            row("unknown/space","LLM",prompt=" 0"),
            row("unknown/negative","LLM",prompt="-1"),row("unknown/nan","LLM",prompt="NaN")))
        by={x["id"]:x["price"] for x in rows}
        self.assertEqual(by["free/model"],"free")
        self.assertEqual(by["paid/model"],"paid")
        self.assertTrue(all(price=="unknown" for id,price in by.items() if id.startswith("unknown/")))

    def test_document_snapshot_only_missing_and_never_free(self):
        snapshot=public_catalog_candidates([])
        self.assertEqual(len(snapshot),107)
        self.assertEqual(len({r["id"] for r in snapshot}),107)
        self.assertTrue(all(r["source"]=="docs" and r["available"] is False
                            and r["price"]=="unknown" and r["prompt_cost"] is None
                            and r["source_date"]=="2026-12-30" for r in snapshot))
        self.assertIn("openai/gpt-6.1-sol",{r["id"] for r in snapshot})
        self.assertIn("anthropic/claude-fable-5.1",{r["id"] for r in snapshot})
        self.assertIn("deepseek-ai/DeepSeek-V4.1-Flash Latest",{r["id"] for r in snapshot})
        live=parse_catalog(listing(row(PREVIEW_MODEL,"LLM",prompt=1),row("openai/gpt-6.1-sol","llm",prompt=1)))
        refs=public_catalog_candidates(live)
        self.assertEqual(len(refs),105)
        self.assertNotIn(PREVIEW_MODEL,{r["id"] for r in refs})
        self.assertNotIn("openai/gpt-6.1-sol",{r["id"] for r in refs})
        self.assertIsNone(preview_candidate(live,True))
        self.assertEqual(preview_candidate([],False)["price"],"public_preview")
        self.assertFalse(preview_candidate([],False)["available"])
        # Exact alias is not silently mapped to a distinct API identifier.
        api=parse_catalog(listing(row("deepseek-ai/DeepSeek-V4.1-Flash-Latest","LLM",prompt=1)))
        self.assertIn("deepseek-ai/DeepSeek-V4.1-Flash Latest",{r["id"] for r in public_catalog_candidates(api)})

    def test_actual_returned_count_without_pagination_guess(self):
        rows,d=parse_catalog_details(listing(*[row(f"provider/model-{i}","llm") for i in range(250)]))
        self.assertEqual(len(rows),250)
        self.assertEqual(d["returned_count"],250)
        self.assertEqual(d["unique_count"],250)
        self.assertFalse(d["complete_verified"])
        self.assertFalse(d["pagination_documented"])
        empty,diag=parse_catalog_details(listing())
        self.assertEqual(empty,[])
        self.assertEqual(diag["returned_count"],0)
        with self.assertRaisesRegex(ValueError,"получено 2, отброшено 2"):
            parse_catalog_details(listing(None,{"id":"bad\nvalue"}))

    def test_read_only_no_key_request_and_large_bound(self):
        class Response:
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def read(self,n): return json.dumps(listing(row("test/model","llm"))).encode()
        with patch("model_catalog.urllib.request.build_opener") as opener:
            opener.return_value.open.return_value=Response()
            result=fetch_catalog("")
            request=opener.return_value.open.call_args.args[0]
            self.assertEqual(request.get_method(),"GET")
            self.assertIsNone(request.data)
            self.assertIsNone(request.get_header("Authorization"))
            self.assertEqual(result["data"][0]["id"],"test/model")
        self.assertGreaterEqual(LIMIT,16*1024*1024)

if __name__=="__main__":
    unittest.main()
