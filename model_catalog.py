"""Cloud.ru Foundation Models catalog. Only a fixed, read-only GET is used."""
import json
import re
import urllib.request
import urllib.error
from urllib.parse import urlsplit
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone

MODELS_ENDPOINT = "https://foundation-models.api.cloud.ru/v1/models"
DOCS_URL = "https://cloud.ru/docs/foundation-models/ug/topics/api-ref__specs"
PRICING_URL = "https://cloud.ru/products/evolution-ai-factory/catalog-foundation-models"
ID_RE = re.compile(r"(?=.{1,200}\Z)[A-Za-z0-9](?:[A-Za-z0-9_.:/+ @~-]*[A-Za-z0-9_.:/+@~-])?\Z")
TTL = 600
PREVIEW_MODEL = "GigaChat/GigaChat-4-708B-A41"
PREVIEW_CHECK_DATE = "2026-12-30"
PREVIEW_DOC = "https://cloud.ru/docs/foundation-models/ug/topics/overview__available__models"
# Provider models may include very long README metadata. Fail on the whole
# response above this bound rather than silently truncating the model list.
LIMIT = 16 * 1024 * 1024
MAX_ROWS = 20000
PUBLIC_CATALOG_DATE = "2026-12-30"
PUBLIC_CATALOG_URL = PREVIEW_DOC
# Exact IDs and context values from both official tables (internal and partner).
# This is a dated reference snapshot, not an account-verified complete list.
# No inferred tariffs or model aliases; partner IDs are literal source values.
PUBLIC_CATALOG = (
    ('GigaChat/GigaChat-4-37B-A3','LLM',262144,'cloud.ru'),
    ('GigaChat/GigaChat-4-708B-A41','LLM',1000000,'cloud.ru'),
    ('ai-sage/GigaChat3.5-432B-A28B','LLM',262144,'cloud.ru'),
    ('GigaChat/GigaChat-3-Pro','LLM',262144,'cloud.ru'),
    ('ai-sage/GigaChat3-10B-A1.8B','LLM',262144,'cloud.ru'),
    ('GigaChat/GigaASR','STT',None,'cloud.ru'),
    ('GigaChat/SaluteSpeech','TTS',None,'cloud.ru'),
    ('ai-sage/Giga-Embeddings-instruct-3B','Embedding',8192,'cloud.ru'),
    ('ai-sage/Giga-Embeddings-instruct-480M','Embedding',8192,'cloud.ru'),
    ('hivetrace/HiveTraceGuard-Pro','Guard',40960,'cloud.ru'),
    ('MiniMaxAI/MiniMax-M3','LLM',524288,'cloud.ru'),
    ('openai/gpt-oss-120b','LLM',131072,'cloud.ru'),
    ('Qwen/Qwen3.5-397B-A17B','LLM',262144,'cloud.ru'),
    ('Qwen/Qwen3.6-35B-A3B','LLM',262144,'cloud.ru'),
    ('Qwen/Qwen3-Coder-Next','LLM',262144,'cloud.ru'),
    ('Qwen/Qwen3-Embedding-0.6B','Embedding',32768,'cloud.ru'),
    ('Qwen/Qwen3-VL-Embedding-2B','Embedding',32768,'cloud.ru'),
    ('Qwen/Qwen3-VL-Embedding-8B','Embedding',32768,'cloud.ru'),
    ('BAAI/bge-m3','Embedding',8192,'cloud.ru'),
    ('Qwen/Qwen3-Reranker-0.6B','Rerank',40960,'cloud.ru'),
    ('Qwen/Qwen3-VL-Reranker-2B','Rerank',32768,'cloud.ru'),
    ('Qwen/Qwen3-VL-Reranker-8B','Rerank',32768,'cloud.ru'),
    ('BAAI/bge-reranker-v2-m3','Rerank',8192,'cloud.ru'),
    ('deepseek-ai/DeepSeek-OCR-2','OCR',8192,'cloud.ru'),
    ('openai/whisper-large-v3','STT',448,'cloud.ru'),
    # External / partner models (second table).
    ('anthropic/claude-fable-5','LLM',1000000,'partner'),
    ('anthropic/claude-fable-5.1','LLM',1000000,'partner'),
    ('anthropic/claude-haiku-4.5','LLM',200000,'partner'),
    ('anthropic/claude-opus-4.5','LLM',200000,'partner'),
    ('anthropic/claude-opus-4.6','LLM',1000000,'partner'),
    ('anthropic/claude-opus-4.7','LLM',1000000,'partner'),
    ('anthropic/claude-opus-4.8','LLM',1000000,'partner'),
    ('anthropic/claude-opus-5','LLM',1000000,'partner'),
    ('anthropic/claude-opus-5.5','LLM',1000000,'partner'),
    ('anthropic/claude-sonnet-4.6','LLM',1000000,'partner'),
    ('anthropic/claude-sonnet-5','LLM',1000000,'partner'),
    ('anthropic/claude-sonnet-5.5','LLM',1000000,'partner'),
    ('deepseek-ai/DeepSeek-V4.1-Flash-1214','LLM',1048576,'partner'),
    ('deepseek-ai/DeepSeek-V4.1-Flash-1017','LLM',1048576,'partner'),
    ('deepseek-ai/DeepSeek-V4.1-Flash Latest','LLM',1048576,'partner'),
    ('google/gemini-2.5-flash-image','LLM',32768,'partner'),
    ('google/gemini-3-flash-preview','LLM',1048576,'partner'),
    ('google/gemini-3-pro-image-preview','LLM',65536,'partner'),
    ('google/gemini-3.1-flash-image-preview','LLM',65536,'partner'),
    ('google/gemini-3.1-flash-lite','LLM',1048576,'partner'),
    ('google/gemini-3.1-flash-lite-image','LLM',65536,'partner'),
    ('google/gemini-3.1-pro-preview','LLM',1048576,'partner'),
    ('google/gemini-3.5-flash','LLM',1048576,'partner'),
    ('google/gemini-3.5-flash-lite','LLM',1048576,'partner'),
    ('google/gemini-3.6-flash','LLM',1048576,'partner'),
    ('google/gemini-3.7-flash','LLM',1048576,'partner'),
    ('google/gemini-3.8-flash','LLM',1048576,'partner'),
    ('google/gemini-embedding-001','Embedding',200000,'partner'),
    ('meta-llama/llama-3.3-70b-instruct','LLM',131072,'partner'),
    ('moonshotai/kimi-k2.7-code','LLM',262144,'partner'),
    ('moonshotai/kimi-k3','LLM',1048576,'partner'),
    ('openai/chatgpt-4o-latest','LLM',128000,'partner'),
    ('openai/gpt-4.1','LLM',1047576,'partner'),
    ('openai/gpt-4.1-mini','LLM',1047576,'partner'),
    ('openai/gpt-4o-mini','LLM',128000,'partner'),
    ('openai/gpt-5','LLM',400000,'partner'),
    ('openai/gpt-5-mini','LLM',400000,'partner'),
    ('openai/gpt-5-nano','LLM',400000,'partner'),
    ('openai/gpt-5.1','LLM',400000,'partner'),
    ('openai/gpt-5.2','LLM',400000,'partner'),
    ('openai/gpt-5.3-codex','LLM',400000,'partner'),
    ('openai/gpt-5.4','LLM',1050000,'partner'),
    ('openai/gpt-5.4-mini','LLM',400000,'partner'),
    ('openai/gpt-5.4-nano','LLM',400000,'partner'),
    ('openai/gpt-5.4-pro','LLM',1050000,'partner'),
    ('openai/gpt-5.5','LLM',1050000,'partner'),
    ('openai/gpt-5.5-pro','LLM',1050000,'partner'),
    ('openai/gpt-5.6-luna','LLM',1050000,'partner'),
    ('openai/gpt-5.6-sol','LLM',1050000,'partner'),
    ('openai/gpt-5.6-terra','LLM',1050000,'partner'),
    ('openai/gpt-6-astra','LLM',1050000,'partner'),
    ('openai/gpt-6-luna','LLM',1050000,'partner'),
    ('openai/gpt-6-sol','LLM',1050000,'partner'),
    ('openai/gpt-6.1-sol','LLM',1050000,'partner'),
    ('openai/gpt-chat-latest','LLM',400000,'partner'),
    ('openai/gpt-oss-20b','LLM',131072,'partner'),
    ('openai/text-embedding-3-large','Embedding',200000,'partner'),
    ('openai/text-embedding-3-small','Embedding',200000,'partner'),
    ('qwen/qwen3.6-27b','LLM',262144,'partner'),
    ('qwen/qwen3.6-flash','LLM',1000000,'partner'),
    ('qwen/qwen3.6-plus','LLM',1000000,'partner'),
    ('qwen/qwen3.7-flash','LLM',1000000,'partner'),
    ('qwen/qwen3.7-max','LLM',1000000,'partner'),
    ('qwen/qwen3.7-plus','LLM',1000000,'partner'),
    ('qwen/qwen3.8-2.4t-a95b','LLM',1048576,'partner'),
    ('qwen/qwen3.8-27b','LLM',1000000,'partner'),
    ('qwen/qwen3.8-flash','LLM',1000000,'partner'),
    ('qwen/qwen3.8-max','LLM',1000000,'partner'),
    ('qwen/qwen3.8-omni-flash','LLM',1000000,'partner'),
    ('xiaomi/mimo-v2.6-flash','LLM',1050000,'partner'),
    ('xiaomi/mimo-v2.6-pro','LLM',1050000,'partner'),
    ('xiaomi/mimo-v2.6-pro-ultraspeed','LLM',1048576,'partner'),
    ('z-ai/glm-4.5-air','LLM',131072,'partner'),
    ('z-ai/glm-4.6','LLM',204800,'partner'),
    ('z-ai/glm-4.6v','LLM',131072,'partner'),
    ('z-ai/glm-4.7-flash','LLM',200000,'partner'),
    ('z-ai/glm-5','LLM',202752,'partner'),
    ('z-ai/glm-5.3-flash','LLM',1048576,'partner'),
    ('z-ai/glm-5.3-flashx','LLM',1048576,'partner'),
    ('z-ai/glm-5v-turbo','LLM',202752,'partner'),
    ('zai-org/GLM-5.2','LLM',1048576,'partner'),
    ('zai-org/GLM-5.3','LLM',1048576,'partner'),
)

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
    except (OSError,ValueError,TypeError,RecursionError):
        raise ValueError("Не удалось загрузить каталог Cloud.ru.") from None

def _cost(value):
    # Missing, bool, NaN, negative, malformed and ambiguous values are not zero.
    if type(value) not in (int,float,str) or len(str(value))>40:
        return None
    if isinstance(value,str) and not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?",value):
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

# Type matching is explicit, never a substring test (e.g. "not-llm").
_CHAT_TYPES = frozenset((
    "llm","llm-model","chat","chat-model","chat-completion","chat-completions",
    "text-generation","text-generation-model","text-to-text","language-model",
    "large-language-model","large-language-models","conversational-model",
    "llm-chat","multimodal-llm","language-generation",
))
_NONCHAT_TYPES = frozenset((
    "embedding","embeddings","embedder","embedding-model","text-embedding","rerank",
    "reranker","reranking","rerank-model","stt","asr","tts","speech-to-text",
    "automatic-speech-recognition","audio-to-text","text-to-speech","text-to-audio","guard","guard-model",
    "moderation","ocr","ocr-model","image","image-generation","imagegen",
    "text-to-image","audio","audio-generation","classification",
))
_CHAT_PATHS = frozenset(("/v1/chat/completions","/chat/completions"))
_NONCHAT_PATHS = frozenset((
    "/v1/embeddings","/embeddings","/v1/rerank","/v2/rerank","/rerank","/score",
    "/v1/audio/transcriptions","/audio/transcriptions","/v1/audio/speech",
    "/audio/speech","/v1/images/generations","/images/generations",
    "/v1/moderations","/moderations","/v1/ocr","/ocr",
))

def _canonical_type(value):
    return re.sub(r"[^a-z0-9]+","-",value.casefold().strip()).strip("-") if isinstance(value,str) else ""

def _path(value):
    # URI is strictly metadata for capability classification, never a fetch URL.
    if not isinstance(value,str) or not value.strip() or len(value)>3000:
        return None
    try:
        parts=urlsplit(value.strip())
    except ValueError:
        return None
    if parts.scheme and parts.scheme.casefold() not in ("http","https"):
        return None
    return "/"+parts.path.strip("/")

def _chat_status(meta, model):
    typ=_canonical_type(meta.get("type"))
    type_chat=typ in _CHAT_TYPES
    type_nonchat=typ in _NONCHAT_TYPES
    endpoints=meta.get("endpoints")
    chat_endpoint=False
    nonchat_endpoint=False
    conflicting_endpoint=False
    if isinstance(endpoints,list):
        for endpoint in endpoints:
            if not isinstance(endpoint,dict):
                continue
            method=endpoint.get("method")
            if not isinstance(method,str) or method.strip().upper()!="POST":
                continue
            paths={_path(endpoint.get("path")),_path(endpoint.get("uri"))}
            if paths & _CHAT_PATHS and paths & _NONCHAT_PATHS:
                conflicting_endpoint=True
            if paths & _CHAT_PATHS:
                chat_endpoint=True
            if paths & _NONCHAT_PATHS:
                nonchat_endpoint=True
    # Guard and similar specialist models may expose chat/completions yet
    # are not general conversation models. Current docs identify this exact
    # OCR model; its live API type is image+text-to-text, not LLM.
    if type_nonchat:
        return "nonchat","known_type"
    if model=="deepseek-ai/DeepSeek-OCR-2" and typ in ("image-text-to-text","ocr",""):
        return "nonchat","documented_specialist"
    if conflicting_endpoint:
        return "unknown","conflicting_metadata"
    if chat_endpoint:
        return "chat","endpoint"
    if nonchat_endpoint:
        if type_chat:
            return "unknown","conflicting_metadata"
        return "nonchat","known_endpoint"
    if not endpoints:
        if type_chat:
            return "chat","known_type"
        if model==PREVIEW_MODEL:
            # Official exact GigaChat Preview ID is documented for chat.
            # Missing/unknown typing alone is not contradictory.
            return "chat","documented_preview"
    return "unknown","metadata_incomplete"

def _sort_rows(rows):
    status_order={"chat":0,"unknown":1,"nonchat":2,"router":3}
    price_order={"free":0,"paid":1,"unknown":2,"router":3,"nonchat":4}
    return sorted(rows,key=lambda m:(status_order[m["chat_status"]],
                    price_order[m["price"]],m["name"].casefold(),m["id"]))

def parse_catalog_details(payload):
    """Return all valid unique exact IDs and diagnostics for the actual data array.

    The official specification has no pagination parameters. This counts only
    the current response, and never claims it is complete for the user's key.
    """
    if not isinstance(payload,dict) or not isinstance(payload.get("data"),list):
        raise ValueError("Cloud.ru вернул неверный формат каталога.")
    entries=payload["data"]
    if len(entries)>MAX_ROWS:
        raise ValueError("Каталог превышает допустимый размер.")
    by_id={}
    duplicates=set()
    duplicate_count=0
    invalid_count=0
    for entry in entries:
        if not isinstance(entry,dict):
            invalid_count+=1
            continue
        model=entry.get("id")
        if not isinstance(model,str) or not ID_RE.fullmatch(model):
            invalid_count+=1
            continue
        meta=entry.get("metadata")
        if not isinstance(meta,dict):
            meta={}
        prompt=_cost(meta.get("prompt_tokens_cost"))
        generated=_cost(meta.get("generated_tokens_cost"))
        billable=meta.get("is_billable")
        status,basis=_chat_status(meta,model)
        router=model.casefold()=="auto" or model.casefold().endswith("/auto")
        if router:
            status,basis="router","router_id"
            price="router"
        elif (prompt is not None and prompt>0) or (generated is not None and generated>0):
            price="paid"
        elif prompt is not None and generated is not None and prompt==0 and generated==0:
            # Zero costs for an unknown capability must not enable chat/free use.
            price={"chat":"free","nonchat":"nonchat"}.get(status,"unknown")
        else:
            price="unknown"
        size=next((v for v in (entry.get("context_length"),entry.get("max_model_len"),
                             meta.get("context_length"),meta.get("max_model_len"))
                   if type(v) is int and 1<=v<=100_000_000),None)
        row={"id":model,"name":_text(meta.get("name"),model),
              "provider":_text(meta.get("provider"),_text(entry.get("owned_by"),"Не указан")),
              "kind":_text(meta.get("type"),"Не указан"),"context_length":size,
              "chat":status=="chat","chat_status":status,"chat_basis":basis,"price":price,
              "prompt_cost":str(prompt) if prompt is not None else None,
              "generated_cost":str(generated) if generated is not None else None,
              "is_billable":billable if type(billable) is bool else None,
              "source":"api","available":True}
        if model in by_id:
            duplicates.add(model)
            duplicate_count+=1
            original=by_id[model]
            if original["chat_status"]!=row["chat_status"] and not router:
                original.update(chat=False,chat_status="unknown",chat_basis="conflicting_duplicates")
            # Ambiguous prices are never evidence of a zero tariff, even for
            # identical repeated rows. Keep routers permanently disabled.
            original.update(price="router" if router else "unknown",ambiguous=True,
                            prompt_cost=None,generated_cost=None,is_billable=None)
            continue
        by_id[model]=row
    if entries and not by_id:
        raise ValueError(f"Каталог не содержит корректных идентификаторов (получено {len(entries)}, отброшено {invalid_count}).")
    rows=_sort_rows(by_id.values())
    diagnostics={"returned_count":len(entries),"unique_count":len(rows),
                 "invalid_count":invalid_count,"duplicate_count":duplicate_count,
                 "duplicate_ids":sorted(duplicates),
                 "chat_count":sum(r["chat_status"]=="chat" for r in rows),
                 "nonchat_count":sum(r["chat_status"]=="nonchat" for r in rows),
                 "unknown_chat_count":sum(r["chat_status"]=="unknown" for r in rows),
                 "router_count":sum(r["chat_status"]=="router" for r in rows),
                 "pagination_documented":False,"complete_verified":False}
    return rows,diagnostics

def parse_catalog(payload):
    """Compatible list-only parser."""
    return parse_catalog_details(payload)[0]

def public_catalog_candidates(rows):
    """Dated public documentation references absent from the returned API rows.

    No HTTP request, key, inferred tariff, or generation authority. The snapshot
    covers both tables visible in the official documentation on the stated date,
    not verified against the user account, and never overrides a returned ID.
    """
    known={r["id"] for r in rows}
    return _sort_rows([
        {"id":model,"name":model,"provider":provider,"kind":typ,
         "context_length":context,"chat":typ=="LLM",
         "chat_status":"chat" if typ=="LLM" else "nonchat","chat_basis":"public_docs",
         "price":"unknown","prompt_cost":None,"generated_cost":None,"is_billable":None,
         "source":"docs","available":False,"source_date":PUBLIC_CATALOG_DATE,
         "source_url":PUBLIC_CATALOG_URL}
        for model,typ,context,provider in PUBLIC_CATALOG if model not in known
    ])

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
            "chat_status":"chat","chat_basis":"public_docs","source":"docs",
            "available":bool(row and fresh),
            "source_date":PREVIEW_CHECK_DATE,"source_url":PREVIEW_DOC,
            "tariff_checked_date":PREVIEW_CHECK_DATE,"tariff_source":PREVIEW_DOC}
