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
from ayari_planning import Planner
from ayari_backup import backup
from ayari_autobackup import AutoBackup
from ayari_delegation import delegation_preview
from ayari_schedule import PersonalSchedule
from ayari_insights import Insights

ROOT = Path(__file__).resolve().parent
AGENTS = frozenset(ROLES)
MAX_BODY = 256 * 1024
MIMES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
         ".png": "image/png", ".woff2": "font/woff2"}

class Application:
    def __init__(self, path, provider=None, catalog_provider=None, stream_provider=None, *, automatic_backups=False):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self.chat = Conversations(path, provider=provider, catalog_provider=catalog_provider, stream_provider=stream_provider)
        self.memory = Memory(path)
        self.tools = WorkTools(path)
        self.path = path
        self.planner = Planner(path)
        self.personal_schedule = PersonalSchedule(path)
        self.insights = Insights(path)
        self.autobackup = AutoBackup(path, enabled=automatic_backups)
        self.csrf = secrets.token_urlsafe(32)
        self.evidence_lock = threading.Lock()
        self.context_lock = threading.Lock()
        self.context_previews = {}

    @staticmethod
    def agent(value):
        if not isinstance(value, str) or value not in AGENTS:
            raise ValueError("Неизвестный персонаж.")
        return value

    def _observe_ayari_overdue(self):
        # An observation is a real local sample, not backfilled history. A
        # temporarily busy database must not undo a successful task mutation.
        try:
            self.insights.observe_overdue("attendant")
        except sqlite3.Error:
            pass

    def state(self, agent, view="full"):
        if view not in ("full","chat","memory","growth","tools"):
            raise ValueError("Неизвестный раздел.")
        if agent=="attendant" and view!="full":
            view="tools"
        conversation=self.chat.state(agent) if view in ("chat","full") else self.chat.profile(agent)
        if view!="full":
            # The message list already contains actual questions and answers.
            # Do not send duplicate response evidence in every UI refresh.
            conversation=dict(conversation,requests=[
                {k:v for k,v in request.items() if k not in ("evidence","answer")}
                for request in conversation.get("requests",[])])
        if view=="full":
            memory=self.memory.state(agent)
        elif view=="growth":
            memory=self.memory.state(agent)
            memory.pop("records",None)
        else:
            memory=self.memory.summary(agent)
        tools=self.tools.state(agent) if view in ("full","tools") else {}
        if agent=="attendant" and view in ("full","tools"):
            self._observe_ayari_overdue()
        return {"agent": agent, "roles": ROLES, "conversation": conversation,
                "memory":memory,"tools":tools,"view":view}

    def route(self, path, data):
        if path == "/api/chat/catalog":
            if data:
                raise ValueError("Каталог не принимает дополнительных параметров.")
            return self.chat.load_catalog()
        if path == "/api/chat/catalog/state":
            if data:
                raise ValueError("Каталог не принимает дополнительных параметров.")
            return self.chat.catalog_state()
        if path == "/api/chat/configure":
            return self.chat.configure({k:v for k,v in data.items() if k != "agent"})
        agent = self.agent(data.get("agent"))
        data = {k:v for k,v in data.items() if k != "agent"}
        if path == "/api/chat/progress":
            if set(data)!={"request_id"}:
                raise ValueError("Нужен идентификатор запроса.")
            result=self.chat.progress(agent,data["request_id"])
            # Polling only observes durable requests; it never sends a model.
            # Reconcile a completed response if original HTTP client disconnected.
            if result.get("status") in ("complete","unknown","cancelled","failed") and result.get("evidence"):
                warnings=self.save_evidence(result)
                if warnings:
                    result=dict(result,memory_warning="; ".join(warnings))
            return {k:v for k,v in result.items() if k!="evidence"}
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
        if path == "/api/memory/browse":
            return self.memory.browse(agent,data)
        if path == "/api/memory/detail":
            return self.memory.detail(agent,data)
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
        if path == "/api/ayari/delegation/preview":
            return delegation_preview(agent, data)
        if path == "/api/ayari/action":
            action = data.get("action")
            if action in ("schedule_get", "schedule_weekly", "schedule_override", "schedule_leave_add", "schedule_leave_remove", "schedule_year", "schedule_upcoming"):
                return self.personal_schedule.action(agent, action, data)
            if action == "insights_report":
                return self.insights.action(agent, "report", dict(data, action="report"))
            if action == "backup_status":
                if agent != "attendant" or set(data) != {"action"}:
                    raise ValueError("Резервная копия доступна в кабинете Аяри.")
                return self.autobackup.status()
            if action == "backup":
                if agent != "attendant" or set(data) != {"action"}:
                    raise ValueError("Резервная копия доступна в кабинете Аяри.")
                return backup(self.path)
            return self.planner.action(agent, action, data)
        if path == "/api/tools/action":
            action=data.get("action")
            result=self.tools.action(agent, action, data)
            if action=="task_assign" or (agent=="attendant" and action in ("task_add","task_update","task_delete","task_trash_restore","task_trash_purge","recurrence_stop","task_checklist_toggle")):
                self._observe_ayari_overdue()
            return result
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
        choices=[]
        for ref in refs:
            if not ref.startswith(("r:","l:")):
                raise ValueError("Неизвестный источник памяти.")
            kind="record" if ref.startswith("r:") else "lesson"
            try:
                item=self.memory.detail(agent,{"type":kind,"id":ref[2:]})
            except ValueError:
                raise ValueError("Выбранная память недоступна или отозвана.") from None
            if kind=="record":
                choices.append(item["title"]+": "+item["text"])
            else:
                outcome="Помогло" if item["outcome"]=="helped" else "Не помогло"
                choices.append(f"Урок ({outcome}, оценка {item['rating']}/5): {item['method']}")
        return "\n\n".join(choices)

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
            try:
                self.send_response(code)
                self.secure_headers()
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
                # The browser may reload during an authorized stream. The
                # durable request has already been saved; never resend it.
                self.close_connection=True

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
                    args=parse_qs(parts.query)
                    agent = app.agent(args.get("agent", ["empress"])[0])
                    self.json(200, app.state(agent,args.get("view",["full"])[0]))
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

def create_server(path, port=0, provider=None, catalog_provider=None, stream_provider=None,
                  *, automatic_backups=False):
    app = Application(path, provider, catalog_provider, stream_provider,
                      automatic_backups=automatic_backups)

    class LocalServer(ThreadingHTTPServer):
        def server_close(self):
            app.autobackup.close()
            super().server_close()

    server = LocalServer(("127.0.0.1", port), handler_for(app))
    server.daemon_threads = True
    app.autobackup.start()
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
        with create_server(args.data, args.port, automatic_backups=True) as server:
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
