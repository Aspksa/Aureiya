"""Cloud.ru Foundation Models catalog. Only a fixed, read-only GET is used."""
import json
import re
import urllib.request
import urllib.error
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone

MODELS_ENDPOINT = "https://foundation-models.api.cloud.ru/v1/models"
DOCS_URL = "https://cloud.ru/docs/foundation-models/ug/topics/api-ref__specs"
PRICING_URL = "https://cloud.ru/products/evolution-ai-factory/catalog-foundation-models"
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/+-]{0,199}\Z")
TTL = 600
PREVIEW_MODEL = "GigaChat/GigaChat-4-708B-A41"
PREVIEW_CHECK_DATE = "2026-12-30"
PREVIEW_DOC = "https://cloud.ru/docs/foundation-models/ug/topics/overview__available__models"
LIMIT = 2 * 1024 * 1024

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Перенаправление каталога запрещено.")

def fetch_catalog(key):
    headers = {"Accept":"application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(MODELS_ENDPOINT, headers=headers, method="GET")
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=12) as res:
            body = res.read(LIMIT+1)
        if len(body)>LIMIT:
            raise ValueError("Каталог слишком большой.")
        return json.loads(body)
    except urllib.error.HTTPError as exc:
        # Never pass remote body or authorization headers to browser/logs.
        code = exc.code
        exc.close()
        if code in (401,403):
            raise ValueError("Cloud.ru: проверьте доступ и API-ключ.") from None
        raise ValueError(f"Cloud.ru: каталог недоступен (HTTP {code}).") from None
    except (OSError,ValueError,TypeError):
        raise ValueError("Не удалось загрузить каталог Cloud.ru.") from None

def _cost(value):
    # Missing, bool, NaN, negative, malformed and ambiguous values are not zero.
    if type(value) not in (int,float,str) or len(str(value))>40:
        return None
    try:
        cost=Decimal(str(value))
        if not cost.is_finite() or cost<0 or cost>Decimal("1e12"):
            return None
        return cost
    except InvalidOperation:
        return None

def _text(value, default="", limit=160):
    return value[:limit] if isinstance(value,str) and value.strip() else default

def _chat(meta):
    typ = _text(meta.get("type")).strip().casefold()
    endpoints = meta.get("endpoints")
    if typ and typ not in ("llm","chat","text-generation","text_generation"):
        return False
    if isinstance(endpoints,list) and endpoints:
        valid=any(isinstance(ep,dict) and ep.get("method","").upper()=="POST"
                  and ep.get("path","").rstrip("/") in ("/v1/chat/completions","/chat/completions","v1/chat/completions","chat/completions")
                  for ep in endpoints
                  if isinstance(ep,dict) and isinstance(ep.get("method",""),str) and isinstance(ep.get("path",""),str))
        return valid
    # Explicitly typed LLM with no endpoint list: chat candidate; unknown type
    # remains displayed separately, not eligible for automatic free selection.
    return typ in ("llm","chat","text-generation","text_generation")

def parse_catalog(payload):
    if not isinstance(payload,dict) or not isinstance(payload.get("data"),list):
        raise ValueError("Cloud.ru вернул неверный формат каталога.")
    if len(payload["data"])>2000:
        raise ValueError("Каталог превышает допустимый размер.")
    by_id={}
    duplicates=set()
    for entry in payload["data"]:
        if not isinstance(entry,dict):
            continue
        model=entry.get("id")
        if not isinstance(model,str) or not ID_RE.fullmatch(model):
            continue
        if model in by_id:
            duplicates.add(model);continue
        meta=entry.get("metadata")
        if not isinstance(meta,dict):
            meta={}
        prompt=_cost(meta.get("prompt_tokens_cost"))
        generated=_cost(meta.get("generated_tokens_cost"))
        billable=meta.get("is_billable")
        chat=_chat(meta)
        # Exact GigaChat Preview is explicitly documented as an LLM supporting
        # chat/completions. A missing type/endpoints field must not hide it.
        typ=_text(meta.get("type")).strip().casefold()
        if model==PREVIEW_MODEL and typ not in ("embedding","rerank","stt","tts","guard","ocr","image","image-generation","audio") and not meta.get("endpoints"):
            chat=True
        router=model.casefold()=="auto" or model.casefold().endswith("/auto")
        if router:
            price="router"
        elif (prompt is not None and prompt>0) or (generated is not None and generated>0):
            price="paid"
        elif prompt is not None and generated is not None and prompt==0 and generated==0:
            price="free" if chat else "nonchat"
        else:
            price="unknown"
        size=entry.get("context_length") or entry.get("max_model_len")
        if type(size) is not int or not 1<=size<=100_000_000:
            size=None
        by_id[model]={"id":model,"name":_text(meta.get("name"),model),
              "provider":_text(meta.get("provider"),"Не указан"),
              "kind":_text(meta.get("type"),"Не указан"),"context_length":size,
              "chat":bool(chat and not router),"price":price,
              "prompt_cost":str(prompt) if prompt is not None else None,
              "generated_cost":str(generated) if generated is not None else None,
              "is_billable":billable if type(billable) is bool else None}
    for model in duplicates:
        # Even identical duplicates are not accepted as a pricing proof.
        by_id[model]["price"]="unknown"
        by_id[model]["ambiguous"]=True
    if payload["data"] and not by_id:
        raise ValueError("Каталог не содержит корректных идентификаторов.")
    return sorted(by_id.values(),key=lambda m:(not m["chat"],{"free":0,"paid":1,"unknown":2,"router":3,"nonchat":4}[m["price"]],m["name"].casefold(),m["id"]))

def format_checked(timestamp):
    return datetime.fromtimestamp(timestamp,timezone.utc).isoformat(timespec="seconds") if timestamp else None

def preview_candidate(rows, fresh, blocked=False):
    """Dated public tariff evidence is a selectable hint, not a live API price."""
    if blocked:
        return None
    row=next((r for r in rows if r["id"]==PREVIEW_MODEL),None)
    if row and (row["price"]=="paid" or not row["chat"] or row.get("ambiguous")):
        return None
    if row and fresh and row["price"]=="free":
        return None
    return {"id":PREVIEW_MODEL,"name":"GigaChat 4 708B · Preview",
            "provider":"cloud.ru","kind":"LLM","context_length":1000000,
            "chat":True,"price":"public_preview","prompt_cost":None,
            "generated_cost":None,"is_billable":None,
            "tariff_checked_date":PREVIEW_CHECK_DATE,"tariff_source":PREVIEW_DOC}
