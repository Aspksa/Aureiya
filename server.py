"""Local Aureiya web runtime. No external traffic except explicit tool/chat calls."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import argparse
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import threading
import time
from urllib.parse import urlsplit, parse_qs
import webbrowser
from conversation import Conversations, ROLES
from memory import Memory
from worktools import WorkTools

ROOT = Path(__file__).resolve().parent
AGENTS = frozenset(("empress", "elder", "younger"))
MAX_BODY = 256 * 1024
MIMES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
         ".png": "image/png", ".woff2": "font/woff2"}

class Application:
    def __init__(self, path, provider=None, catalog_provider=None):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.chat = Conversations(path, provider=provider, catalog_provider=catalog_provider)
        self.memory = Memory(path)
        self.tools = WorkTools(path)
        self.csrf = secrets.token_urlsafe(32)
        self.evidence_lock = threading.Lock()
        self.context_lock = threading.Lock()
        self.context_previews = {}

    @staticmethod
    def agent(value):
        if not isinstance(value, str) or value not in AGENTS:
            raise ValueError("Неизвестный персонаж.")
        return value

    def state(self, agent):
        return {"agent": agent, "roles": ROLES, "conversation": self.chat.state(agent),
                "memory": self.memory.state(agent), "tools": self.tools.state(agent)}

    def route(self, path, data):
        if path == "/api/chat/catalog":
            if data:
                raise ValueError("Каталог не принимает дополнительных параметров.")
            return self.chat.load_catalog()
        if path == "/api/chat/configure":
            return self.chat.configure({k:v for k,v in data.items() if k != "agent"})
        agent = self.agent(data.get("agent"))
        data = {k:v for k,v in data.items() if k != "agent"}
        if path == "/api/chat/preview":
            refs = data.pop("context_refs", None)
            if refs is not None:
                exact = self.context_text(agent, refs)
                if data.get("context", "") != exact:
                    raise ValueError("Выбранная память изменилась. Проверьте контекст снова.")
            result = self.chat.preview(agent, data)
            if refs is not None:
                with self.context_lock:
                    self.context_previews = {k:v for k,v in self.context_previews.items() if v[3] > time.time()}
                    while len(self.context_previews) >= 50:
                        self.context_previews.pop(next(iter(self.context_previews)))
                    self.context_previews[result["request_id"]] = (agent, tuple(refs), exact, result["expires_at"])
            return result
        if path == "/api/chat/send":
            request_id = data.get("request_id")
            if not isinstance(request_id, str):
                raise ValueError("Неверный идентификатор запроса.")
            with self.context_lock:
                snapshot = self.context_previews.get(request_id)
            if snapshot:
                role, refs, exact, _ = snapshot
                if role != agent or self.context_text(agent, list(refs)) != exact:
                    raise ValueError("Память изменилась или отозвана. Подготовьте новый запрос.")
            result = self.chat.send(agent, data)
            if result.get("status") != "pending":
                with self.context_lock:
                    self.context_previews.pop(request_id, None)
            warnings = self.save_evidence(result)
            if warnings:
                result = dict(result, memory_warning="; ".join(warnings))
            return result
        if path == "/api/memory/add":
            return self.memory.add(agent, data)
        if path == "/api/memory/search":
            return self.memory.search(agent, data.get("query"))
        if path == "/api/memory/review":
            return self.memory.review(agent, data)
        if path == "/api/memory/share":
            return self.memory.share(agent, data)
        if path == "/api/memory/revoke":
            return self.memory.revoke(agent, data)
        if path == "/api/tools/action":
            return self.tools.action(agent, data.get("action"), data)
        if path == "/api/tools/search":
            if agent not in ("empress", "younger"):
                raise ValueError("Публичный поиск выполняет Мию или Аурэйя.")
            # This route receives only an expressly submitted public query.
            return self.tools.search_public(data.get("query"), data.get("source"))
        raise ValueError("Неизвестная операция.")

    def context_text(self, agent, refs):
        if not isinstance(refs, list) or not refs or len(refs) > 40 or any(
                not isinstance(ref, str) or len(ref) > 100 for ref in refs):
            raise ValueError("Неверный список источников памяти.")
        if len(set(refs)) != len(refs):
            raise ValueError("Источник памяти повторяется.")
        state = self.memory.state(agent)
        choices = {}
        for record in state["records"]:
            choices["r:" + record["id"]] = record["title"] + ": " + record["text"]
        for lesson in state["lessons"] + state["shared"]:
            outcome = "Помогло" if lesson["outcome"] == "helped" else "Не помогло"
            choices["l:" + lesson["id"]] = f"Урок ({outcome}, оценка {lesson['rating']}/5): {lesson['method']}"
        if any(ref not in choices for ref in refs):
            raise ValueError("Выбранная память недоступна или отозвана.")
        return "\n\n".join(choices[ref] for ref in refs)

    def save_evidence(self, result):
        # Actual responses only. Memory remains local; review/sharing is explicit.
        warnings = []
        for row in result.get("evidence", []):
            with self.evidence_lock:
                try:
                    self.memory.record_result(row["agent"], row["request_id"],
                                              row["question"], row["answer"])
                except (ValueError, KeyError, sqlite3.Error):
                    # Preserve the durable answer; retrying the same request ID
                    # can reconcile local evidence without calling the model.
                    warnings.append("Ответ сохранён, но источник опыта не записан локально.")
        return list(dict.fromkeys(warnings))

def handler_for(app):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            # Avoid logging URLs, prompts, request bodies, or credentials.
            pass

        def secure_headers(self):
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                "base-uri 'none'; frame-ancestors 'none'; form-action 'self'")

        def output(self, code, payload, mime):
            self.send_response(code)
            self.secure_headers()
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def json(self, code, data=None, error=None):
            packet = {"ok": error is None}
            packet.update({"data": data} if error is None else {"error": error})
            self.output(code, json.dumps(packet, ensure_ascii=False).encode("utf-8"),
                        "application/json; charset=utf-8")

        def authorized_host(self):
            expected = f"127.0.0.1:{self.server.server_port}"
            if self.headers.get("Host") != expected:
                self.json(403, error="Недопустимый адрес.")
                return False
            origin = self.headers.get("Origin")
            if origin and origin != "http://" + expected:
                self.json(403, error="Недопустимый источник.")
                return False
            return True

        def do_GET(self):
            if not self.authorized_host():
                return
            parts = urlsplit(self.path)
            try:
                if parts.path == "/api/session":
                    self.json(200, {"csrf": app.csrf})
                    return
                if parts.path == "/api/state":
                    agent = app.agent(parse_qs(parts.query).get("agent", ["empress"])[0])
                    self.json(200, app.state(agent))
                    return
                # Serve only top-level shipped assets, never data or arbitrary paths.
                name = "index.html" if parts.path == "/" else parts.path.removeprefix("/")
                if "/" in name or "\\" in name or Path(name).suffix not in MIMES:
                    self.json(404, error="Не найдено.")
                    return
                file = ROOT / "web" / name
                if not file.is_file():
                    self.json(404, error="Не найдено.")
                    return
                self.output(200, file.read_bytes(), MIMES[file.suffix])
            except ValueError as exc:
                self.json(400, error=str(exc))
            except Exception:
                self.json(500, error="Локальная операция не выполнена.")

        def do_POST(self):
            if not self.authorized_host():
                return
            if not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), app.csrf):
                self.json(403, error="Сессия устарела. Обновите страницу.")
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_BODY:
                    self.json(413, error="Слишком большой запрос.")
                    return
                if self.headers.get_content_type() != "application/json":
                    self.json(415, error="Нужен JSON.")
                    return
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Нужен объект JSON.")
                self.json(200, app.route(urlsplit(self.path).path, data))
            except (ValueError, UnicodeDecodeError) as exc:
                self.json(400, error=str(exc))
            except Exception:
                self.json(500, error="Операция не выполнена. Проверьте состояние перед повтором.")

    return Handler

def create_server(path, port=0, provider=None, catalog_provider=None):
    app = Application(path, provider, catalog_provider)
    server = ThreadingHTTPServer(("127.0.0.1", port), handler_for(app))
    server.daemon_threads = True
    return server

def main():
    parser = argparse.ArgumentParser(description="Aureiya")
    parser.add_argument("--data", default=str(ROOT / "data" / "aureiya.sqlite3"))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    # Prevent a second runtime from invalidating in-flight durable requests.
    lock_path = Path(args.data).resolve().with_suffix(".run.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+b") as lock:
        try:
            if sys.platform == "win32":
                import msvcrt
                lock.seek(0)
                if not lock.read(1):
                    lock.write(b"0"); lock.flush()
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("Aureiya already running for this database.")
            return 1
        with create_server(args.data, args.port) as server:
            url = f"http://127.0.0.1:{server.server_port}/"
            print("Aureiya:", url, flush=True)
            if not args.no_browser:
                threading.Timer(.2, lambda: webbrowser.open(url)).start()
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
    return 0

if __name__ == "__main__":
    sys.exit(main())
