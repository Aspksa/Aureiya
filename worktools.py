"""Private, local-first work tools. No background requests or external storage."""
from __future__ import annotations

import calendar as _calendar
import csv
import html
import io
import ipaddress
import json
import re
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager, closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
from production_calendar import day_info as production_day, period_summary as production_summary
import ayari_tasks as ayari
import ayari_trash as trash

SUPERVISORS = ("empress", "elder", "younger")
ATTENDANT = "attendant"
AGENTS = (*SUPERVISORS, ATTENDANT)
CALENDAR_DAY_LIMIT = 40
CALENDAR_QUEUE_LIMIT = 100
CALENDAR_MONTH_DAY_LIMIT = 20
CALENDAR_MONTH_TOTAL_LIMIT = 240
_CALENDAR_FIELDS = ayari.FULL_FIELDS
_CALENDAR_NOTE = ("Локальный календарь по срокам реальных поручений и личных задач. "
                  "Без внешних календарей и фоновых уведомлений. Просроченные задачи "
                  "могут также быть в выбранных днях.")
STATES = ("open", "in_progress", "done", "cancelled")
PRIORITIES = ("low", "normal", "high")
DOCUMENT_LIMIT = 48_000
MAX_ROWS = 1000
MAX_COLUMNS = 64
NETWORK_LIMIT = 512_000
SOURCES = ("wikipedia", "crossref", "github", "news")

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "Redirect blocked", headers, fp)


def _agent(agent):
    if agent not in AGENTS:
        raise ValueError("Неизвестная личность")
    return agent


def _text(value, label, maximum, *, empty=False):
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value:
        raise ValueError(f"{label}: неверный текст (до {maximum} символов)")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ValueError(f"{label}: недопустимые символы") from None
    if not empty and not value.strip():
        raise ValueError(f"{label}: заполните поле")
    return value.strip()


def _id(data):
    value = data.get("id")
    if type(value) is not int or value < 1:
        raise ValueError("Неверный ID")
    return value


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _date(value):
    if value in ("", None):
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Срок должен быть датой и временем с часовым поясом")
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None or dt.utcoffset() is None:
            raise ValueError()
        if not 1900 <= dt.year <= 2200:
            raise ValueError()
        result = _iso(dt)
    except (ValueError, OverflowError):
        raise ValueError("Срок должен быть датой и временем с часовым поясом") from None
    return result


def _offset(value):
    if type(value) is not int or not -720 <= value <= 840:
        raise ValueError("Неверный часовой пояс")
    return timezone(timedelta(minutes=value))


def _calendar_start(value, today):
    if value is None:
        return today
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Начало календаря должно быть датой ГГГГ-ММ-ДД")
    try:
        start = date.fromisoformat(value)
        if not 1900 <= start.year <= 2200:
            raise ValueError()
    except ValueError:
        raise ValueError("Неверная дата начала календаря") from None
    return start


def _calendar_year_value(value, today):
    if value is None:
        return today.year
    if type(value) is not int or not 1900 <= value <= 2200:
        raise ValueError("Год календаря должен быть числом от 1900 до 2200")
    return value


def _calendar_month_value(value, today):
    if value is None:
        return today.month
    if type(value) is not int or not 1 <= value <= 12:
        raise ValueError("Месяц календаря должен быть числом от 1 до 12")
    return value


def _calendar_group(value):
    if value not in ("all",*ayari.CALENDAR_GROUPS):
        raise ValueError("Неизвестный календарь")
    return value


def _check_expected_task(row,data):
    mismatch="Задача изменилась. Обновите календарь перед переносом"
    if "expected_status" in data and _status(data["expected_status"])!=row["status"]:
        raise ValueError(mismatch)
    if "expected_start_at" in data and _date(data["expected_start_at"])!=row["start_at"]:
        raise ValueError(mismatch)
    if "expected_duration_minutes" in data:
        value=data["expected_duration_minutes"]
        if value is not None and (type(value) is not int or not 1<=value<=10080):
            raise ValueError("Неверная прежняя длительность")
        if value!=row["duration_minutes"]:
            raise ValueError(mismatch)
    if "expected_updated_at" in data:
        value=data["expected_updated_at"]
        try:
            if not isinstance(value,str) or len(value)>40:
                raise ValueError()
            expected=datetime.fromisoformat(value.replace("Z","+00:00"))
            current=datetime.fromisoformat(row["updated_at"])
            if expected.tzinfo is None or expected.utcoffset() is None or current.tzinfo is None:
                raise ValueError()
        except (ValueError,TypeError,OverflowError):
            raise ValueError("Неверная версия задачи") from None
        if expected.astimezone(timezone.utc)!=current.astimezone(timezone.utc):
            raise ValueError(mismatch)


def _priority(value):
    if value not in PRIORITIES:
        raise ValueError("Неверный приоритет")
    return value


def _status(value):
    if value not in STATES:
        raise ValueError("Неверный статус")
    return value


def _safe_url(value):
    value = _text(value, "Ссылка", 2000)
    if any(ord(c) < 33 for c in value) or "\\" in value:
        raise ValueError("Неверная ссылка")
    try:
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError()
        parsed.port
        host = parsed.hostname.rstrip(".").lower()
        try:
            ip = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host or host.endswith((".local", ".internal", ".localhost")):
                raise ValueError()
        else:
            if not ip.is_global:
                raise ValueError()
    except ValueError:
        raise ValueError("Допустима только публичная ссылка HTTP(S)") from None
    return value


def _strip_markup(value, limit=1200):
    if not isinstance(value, str):
        return ""
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", value)).split())[:limit]


def _number(value):
    # Strict decimal notation, not arbitrary spreadsheet formulas.
    s = value.strip().replace("\u00a0", " ").replace("\u202f", " ")
    if " " in s and not re.fullmatch(r"[+-]?\d{1,3}(?: \d{3})+(?:[,.]\d+)?", s):
        return None
    s = s.replace(" ", "").replace(",", ".")
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,2})?", s) or len(s) > 40:
        return None
    try:
        d = Decimal(s)
        if not d.is_finite() or not -80 <= d.adjusted() <= 80:
            return None
        return d
    except InvalidOperation:
        return None


def _csv_summary(text):
    """Bounded CSV parser, with explicit counts of unparsed cells."""
    try:
        sample = text[:8192]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        rows = list(csv.reader(io.StringIO(text, newline=""), dialect, strict=True))
    except csv.Error:
        raise ValueError("CSV: не удалось разобрать таблицу") from None
    if not rows:
        raise ValueError("CSV: пустая таблица")
    if len(rows) > MAX_ROWS + 1 or any(len(row) > MAX_COLUMNS for row in rows):
        raise ValueError("CSV: не более 1000 строк данных и 64 столбцов")
    width = max(map(len, rows))
    headers = rows[0] + [""] * (width - len(rows[0]))
    values = rows[1:]
    result = []
    with localcontext() as ctx:
        ctx.prec = 100
        for i in range(width):
            cells = [(r[i] if i < len(r) else "") for r in values]
            numbers = [n for c in cells if (n := _number(c)) is not None]
            item = {"column": i+1, "name": headers[i].strip()[:100] or f"Столбец {i+1}",
                    "count":len(numbers), "blank":sum(not c.strip() for c in cells),
                    "non_numeric":sum(bool(c.strip()) and _number(c) is None for c in cells)}
            if numbers:
                total = sum(numbers, Decimal(0))
                item |= {"sum":str(total), "min":str(min(numbers)), "max":str(max(numbers)),
                         "mean":str(round(total / len(numbers), 12).normalize())}
            result.append(item)
    return {"rows": len(values),"columns":width,"numeric": result,
            "note":"Первая строка считается заголовком. Формулы не выполняются; суммы по числовым ячейкам."}


# Only explicit markers in an owner-selected document. These are suggestions,
# not inferences about the actual repository, build status, or dependencies.
_PROJECT_RULES = [
    ("todo", "Незавершённое поручение",
     re.compile(r"\b(?:TODO|FIXME|HACK|XXX)\b|\b(?:сделать|исправить|добавить|доработать)\s*:", re.I),
     "Проверить актуальность отметки; сформулировать конкретное действие и критерий готовности."),
    ("limitation", "Ограничение или известная проблема",
     re.compile(r"\b(?:known issues?|limitations?|unsupported|not implemented|does not support|not yet supported|не реализован\w*|не поддержива\w*|ограничени\w*|известн\w* проблем\w*|пока не работа\w*)\b", re.I),
     "Уточнить, сохраняется ли ограничение, и оценить пользу его устранения."),
    ("goal", "Открытая цель",
     re.compile(r"\b(?:planned|roadmap|pending|next steps?|remaining|планирует\w*|предстоит|осталось|следующ\w* шаг\w*|дорожная карта|нужно\s+(?:добавить|исправить|реализовать|доработать))\b", re.I),
     "Выбрать минимальный проверяемый этап, указать результат и возможные зависимости."),
    ("environment", "Сборка или зависимости",
     re.compile(r"\b(?:build requirements?|requires?\s+(?:python|node(?:\.js)?|npm|java|dependencies|windows|linux)|dependencies|dependency|install\s+(?:dependencies|python|node(?:\.js)?)|установ\w*\s+(?:зависимост\w*|python|node(?:\.js)?)|требует\w*\s+(?:python|node(?:\.js)?|windows|linux)|зависимост\w*|сборк\w*)\b", re.I),
     "Сверить записанные требования с выбранной средой и проверить запуск на чистой установке."),
    ("research", "Вопрос для исследования",
     re.compile(r"\b(?:investigate|evaluate|research|benchmark|compare|explore|исследовать|изучить|сравнить|проверить гипотезу|оценить производительность)\b", re.I),
     "Сформулировать вопрос, источники и способ сравнить результат; не считать гипотезу доказанной."),
]


def _project_review(body):
    """Literal line markers with exact contiguous source quotes, capped by rule."""
    suggestions=[]
    category_count={}
    for number,line in enumerate(body.splitlines(),1):
        for category,title,rule,idea in _PROJECT_RULES:
            match=rule.search(line)
            if not match or category_count.get(category,0)>=4:
                continue
            # Keep the actual marker in view, even on a very long line.
            start=max(0,match.start()-70)
            end=min(len(line),start+260)
            quote=line[start:end]
            suggestions.append({"category":category,"title":title,"line":number,
                                "quote":quote,"idea":idea})
            category_count[category]=category_count.get(category,0)+1
            break
        if len(suggestions)>=16:
            break
    return suggestions


class WorkTools:
    def __init__(self, path):
        self.path = str(path)
        # Unique table namespace allows sharing the main SQLite file.
        with self.db() as conn:
            conn.executescript("""
              CREATE TABLE IF NOT EXISTS work_documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, name TEXT NOT NULL,
                kind TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL);
              CREATE INDEX IF NOT EXISTS work_docs_agent ON work_documents(agent,id);
              CREATE TABLE IF NOT EXISTS work_tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, title TEXT NOT NULL,
                note TEXT NOT NULL, due_at TEXT, priority TEXT NOT NULL, status TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, completed_at TEXT,
                assigned_by TEXT, assigned_at TEXT);
              CREATE INDEX IF NOT EXISTS work_tasks_agent ON work_tasks(agent,status,due_at);
              CREATE TABLE IF NOT EXISTS work_findings (
                id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL, title TEXT NOT NULL,
                url TEXT NOT NULL, source TEXT NOT NULL, date TEXT NOT NULL, excerpt TEXT NOT NULL,
                created_at TEXT NOT NULL);
              CREATE INDEX IF NOT EXISTS work_findings_agent ON work_findings(agent,id);
            """)
            # Idempotent migration for older local databases. Existing work
            # remains ordinary private tasks with NULL assignment metadata.
            # Serialize inspection and ALTER so parallel initializers cannot
            # attempt the same schema change.
            conn.execute("BEGIN IMMEDIATE")
            columns={r["name"] for r in conn.execute("PRAGMA table_info(work_tasks)")}
            if "assigned_by" not in columns:
                conn.execute("ALTER TABLE work_tasks ADD COLUMN assigned_by TEXT")
            if "assigned_at" not in columns:
                conn.execute("ALTER TABLE work_tasks ADD COLUMN assigned_at TEXT")
            conn.execute("""CREATE INDEX IF NOT EXISTS work_tasks_assignment
                ON work_tasks(agent,assigned_by,status,due_at)""")
            ayari.migrate(conn,_now())
            trash.migrate(conn)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path, timeout=8)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    @staticmethod
    def _task(row, now, conn=None, private=True):
        return ayari.result_row(row,now,conn,private)

    @staticmethod
    def _overview(conn, now):
        rows = conn.execute("""SELECT agent, SUM(status IN ('open','in_progress')) AS open,
            SUM(status='done') AS done, SUM(status IN ('open','in_progress') AND due_at IS NOT NULL AND due_at<?) AS overdue
            FROM work_tasks WHERE agent IN ('empress','elder','younger') GROUP BY agent""", (_iso(now),)).fetchall()
        counts = {r["agent"]:dict(r) for r in rows}
        # The owner's personal maid is not part of the old court-wide task
        # overview, even in aggregate. A supervisor sees only their own
        # delegation summaries through the separate assigned_tasks projection.
        return [counts.get(a,{"agent":a,"open":0,"done":0,"overdue":0}) for a in SUPERVISORS]

    def state(self, agent):
        _agent(agent)
        now = _now()
        # Default reminder day is UTC+10, consistent with the owner's local timezone.
        local = now.astimezone(_offset(600))
        tomorrow = local.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1)
        with self.db() as conn:
            expansion={"pending":False}
            if agent==ATTENDANT:
                conn.execute("BEGIN IMMEDIATE")
                expansion=ayari.expand_series(conn,local.date()+timedelta(days=ayari.EXPANSION_WINDOW),now)
            documents = [dict(r) for r in conn.execute(
                "SELECT id,name,kind,length(body) AS chars,created_at FROM work_documents WHERE agent=? ORDER BY id DESC LIMIT 200",
                (agent,))]
            tasks = [self._task(r,now,conn) for r in conn.execute(
                f"""SELECT {ayari.FULL_FIELDS} FROM work_tasks WHERE agent=?
                   ORDER BY status IN ('open','in_progress') DESC,
                   CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
                   (all_day_date IS NULL AND due_at IS NULL),COALESCE(all_day_date,due_at),id DESC LIMIT 500""",(agent,))]
            assigned_tasks=[]
            if agent in SUPERVISORS:
                # Deliberately omit note and every private task from Аяри.
                assigned_tasks=[self._task(r,now,conn,private=False) for r in conn.execute(
                    f"""SELECT {ayari.SUMMARY_FIELDS} FROM work_tasks WHERE agent=? AND assigned_by=?
                    ORDER BY status IN ('open','in_progress') DESC,
                    (all_day_date IS NULL AND due_at IS NULL),COALESCE(all_day_date,due_at),id DESC LIMIT 500""",(ATTENDANT,agent))]
            findings = [dict(r) | {"verified":False} for r in conn.execute(
                "SELECT id,title,url,source,date,excerpt,created_at FROM work_findings WHERE agent=? ORDER BY id DESC LIMIT 200",
                (agent,))]
            count = conn.execute("""SELECT
                  SUM((all_day_date IS NOT NULL AND all_day_date<?) OR
                      (all_day_date IS NULL AND due_at IS NOT NULL AND due_at<?)) AS overdue,
                  SUM((all_day_date IS NOT NULL AND all_day_date=?) OR
                      (all_day_date IS NULL AND due_at IS NOT NULL AND due_at>=? AND due_at<?)) AS due
                FROM work_tasks WHERE agent=? AND status IN ('open','in_progress')""",
                (local.date().isoformat(),_iso(now),local.date().isoformat(),_iso(now),_iso(tomorrow),agent)).fetchone()
            overdue, due = count["overdue"] or 0, count["due"] or 0
            overview=self._overview(conn,now) if agent=="empress" else []
            report_data=bool(documents or tasks or assigned_tasks or findings or any(x["open"] or x["done"] for x in overview))
            notifications,notification_count=ayari.pending_reminders(conn,now) if agent==ATTENDANT else ([],0)
            trash_count=conn.execute("SELECT COUNT(*) FROM work_task_trash").fetchone()[0] if agent==ATTENDANT else 0
            open_counts_by_calendar={}
            if agent==ATTENDANT:
                open_counts_by_calendar={g:0 for g in ayari.CALENDAR_GROUPS}
                for r in conn.execute("""SELECT calendar_group,COUNT(*) AS count
                     FROM work_tasks WHERE agent=? AND status IN ('open','in_progress') GROUP BY calendar_group""",(ATTENDANT,)):
                    open_counts_by_calendar[r["calendar_group"]]=r["count"]
            return {"documents":documents,"tasks":tasks,"assigned_tasks":assigned_tasks,"findings":findings,
                    "trash_count":trash_count,"open_counts_by_calendar":open_counts_by_calendar,
                    "open_count":sum(open_counts_by_calendar.values()),"notifications":notifications,"notification_count":notification_count,
                    "recurrence_pending":expansion["pending"],
                    "reminders":{"due":due,"overdue":overdue,"count":due+overdue,"offset_minutes":600},
                    "overview":overview,
                    "report_availability":{"date":local.date().isoformat(),
                        "morning":report_data and 6<=local.hour<12,
                        "evening":report_data and 17<=local.hour<=23,
                        "draft_only":True}}

    @staticmethod
    def _owned(conn, table, agent, item):
        # Table is internal constant, never derived from user input.
        row=conn.execute(f"SELECT * FROM {table} WHERE id=? AND agent=?", (item,agent)).fetchone()
        if row is None:
            raise ValueError("Запись не найдена в личном архиве")
        return row

    def action(self, agent, action, data):
        _agent(agent)
        if not isinstance(data, dict):
            raise ValueError("Неверные данные")
        now = _now()
        stamp = _iso(now)
        if action == "report":
            return self.report(agent,data.get("period"),data.get("offset_minutes",600))
        if action in ("calendar","calendar_month","calendar_year"):
            self._calendar_access(agent)
            offset=data.get("offset_minutes",600)
            group=_calendar_group(data.get("calendar_group","all"))
            if action=="calendar":
                if set(data)-{"action","start_date","offset_minutes","calendar_group"}:
                    raise ValueError("Неизвестный параметр календаря")
                return self.calendar(agent,data.get("start_date"),offset,group)
            if action=="calendar_month":
                if set(data)-{"action","year","month","offset_minutes","calendar_group"}:
                    raise ValueError("Неизвестный параметр календаря")
                return self.calendar_month(agent,data.get("year"),data.get("month"),offset,group)
            if set(data)-{"action","year","offset_minutes","calendar_group"}:
                raise ValueError("Неизвестный параметр календаря")
            return self.calendar_year(agent,data.get("year"),offset,group)
        if action in ("task_add","task_update","task_delete","task_assign") and any(
                k in data for k in ("assigned_by","assigned_at","assignee","target","owner","agent")):
            raise ValueError("Исполнитель и источник поручения задаются системой")
        with self.db() as conn:
            if action in ("task_add","task_update","task_delete","task_assign","task_checklist_toggle",
                          "recurrence_stop","reminder_ack","task_trash_restore","task_trash_purge"):
                conn.execute("BEGIN IMMEDIATE")
            if action in ("task_trash_list","task_trash_restore","task_trash_purge"):
                self._calendar_access(agent)
                if action=="task_trash_list":
                    if set(data)-{"action","limit","offset"}:
                        raise ValueError("Неизвестный параметр корзины")
                    conn.execute("BEGIN")
                    return trash.list_trash(conn,now,data.get("limit",50),data.get("offset",0))
                item=_id(data)
                if action=="task_trash_restore":
                    if set(data)-{"action","id"}:
                        raise ValueError("Неизвестный параметр восстановления")
                    return trash.restore(conn,item,now)
                if set(data)-{"action","id","confirm"}:
                    raise ValueError("Неизвестный параметр удаления из корзины")
                return trash.purge(conn,item,data.get("confirm"))
            if action in ("task_history","task_checklist_toggle","recurrence_stop","reminder_ack"):
                self._calendar_access(agent)
                if action=="task_history":
                    if set(data)-{"action","limit","offset","calendar_group"}:
                        raise ValueError("Неизвестный параметр истории")
                    limit,offset=data.get("limit",50),data.get("offset",0)
                    if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or not 0<=offset<=1000000:
                        raise ValueError("Неверная страница истории")
                    group=_calendar_group(data.get("calendar_group","all"))
                    conn.execute("BEGIN")
                    where="agent=? AND status IN ('done','cancelled')"
                    args=(ATTENDANT,)
                    where,args=self._group_filter(where,args,group)
                    total=conn.execute(f"SELECT COUNT(*) FROM work_tasks WHERE {where}",args).fetchone()[0]
                    rows=conn.execute(f"""SELECT {ayari.FULL_FIELDS} FROM work_tasks WHERE {where}
                       ORDER BY COALESCE(completed_at,updated_at) DESC,id DESC LIMIT ? OFFSET ?""",
                       args+(limit,offset)).fetchall()
                    return {"tasks":[self._task(r,now,conn) for r in rows],"total":total,"limit":limit,"offset":offset,
                            "calendar_group":group}
                if action=="reminder_ack":
                    if set(data)-{"action","notification_id"}:
                        raise ValueError("Неизвестный параметр напоминания")
                    return ayari.ack_reminder(conn,data.get("notification_id"),now)
                item=_id(data)
                row=self._owned(conn,"work_tasks",ATTENDANT,item)
                if action=="recurrence_stop":
                    if set(data)-{"action","id"}:
                        raise ValueError("Неизвестный параметр повторения")
                    return ayari.stop_series(conn,row,now)
                if set(data)-{"action","id","index","done"}:
                    raise ValueError("Неизвестный параметр чек-листа")
                index,done=data.get("index"),data.get("done")
                checklist=ayari.decode(row["checklist_json"])
                if type(index) is not int or not 0<=index<len(checklist) or type(done) is not bool:
                    raise ValueError("Неверный пункт чек-листа")
                checklist[index]["done"]=done
                conn.execute("""UPDATE work_tasks SET checklist_json=?,updated_at=?,occurrence_modified=1
                    WHERE id=? AND agent=?""",(ayari.encode(checklist),now.astimezone(timezone.utc).isoformat(timespec="microseconds"),item,ATTENDANT))
                updated=self._owned(conn,"work_tasks",ATTENDANT,item)
                ayari.record_event(conn,"updated",row,updated,stamp)
                return self._task(updated,now,conn)
            if action == "document_add":
                name = _text(data.get("name"),"Имя файла",200)
                if name in (".","..") or "/" in name or "\\" in name:
                    raise ValueError("Укажите имя, а не путь к файлу")
                kind = name.rsplit(".",1)[-1].lower()
                if kind not in ("txt","md","csv"):
                    raise ValueError("Поддерживаются только .txt, .md, .csv")
                _text(data.get("text"),"Текст",DOCUMENT_LIMIT)
                body = data["text"]  # Keep the original text, including whitespace.
                if len(body.encode("utf-8")) > 160_000:
                    raise ValueError("Документ слишком велик")
                if kind == "csv":
                    _csv_summary(body)
                item=conn.execute("INSERT INTO work_documents(agent,name,kind,body,created_at) VALUES(?,?,?,?,?)",
                                  (agent,name,kind,body,stamp)).lastrowid
                return {"id":item,"name":name,"kind":kind,"chars":len(body)}
            if action == "project_review":
                if agent not in ("empress","younger"):
                    raise ValueError("Анализ возможностей проекта выполняет Мию или Аурэйя")
                item=_id(data)
                row=self._owned(conn,"work_documents",agent,item)
                suggestions=_project_review(row["body"])
                return {"id":item,"name":row["name"],"suggestions":suggestions,
                        "status":"signals" if suggestions else "none",
                        "note":("Только буквальные отметки из выбранного документа; "
                                "репозиторий, код и работоспособность не проверялись. "
                                "Внешних запросов нет. " +
                                ("Предложения требуют проверки." if suggestions else
                                 "Явных отметок не найдено; это не доказывает отсутствие возможностей."))}
            if action in ("document_read","document_summary","document_delete"):
                item = _id(data)
                row = self._owned(conn,"work_documents",agent,item)
                if action == "document_delete":
                    conn.execute("DELETE FROM work_documents WHERE id=? AND agent=?", (item,agent))
                    return {"deleted":item}
                if action == "document_read":
                    return {"id":item,"name":row["name"],"kind":row["kind"],"text":row["body"]}
                body = row["body"]
                result={"id":item,"name":row["name"],"kind":row["kind"],"chars":len(body),
                        "lines":len(body.splitlines()),"words":len(body.split()),"excerpt":body[:1600]}
                if row["kind"]=="csv":
                    result.update(_csv_summary(body))
                return result
            if action in ("task_assign","task_add"):
                assigning=action=="task_assign"
                if assigning and agent not in SUPERVISORS:
                    raise ValueError("Поручение Аяри могут оформить только Аурэйя, Сэйра или Мию")
                owner=ATTENDANT if assigning else agent
                allowed={"action","title","note","due_at","priority"}
                if owner==ATTENDANT:
                    allowed|=ayari.EXTRA_FIELDS
                if assigning:
                    allowed.add("assignment_key")
                if set(data)-allowed:
                    raise ValueError("Неизвестный параметр задачи")
                title = _text(data.get("title"),"Название",200)
                note = _text(data.get("note",""),"Заметка",2000,empty=True)
                priority = _priority(data.get("priority","normal"))
                meta=ayari.metadata(conn,data,None,text_validator=_text,date_validator=_date,
                                    url_validator=_safe_url,allow_docs=not assigning) if owner==ATTENDANT else {}
                due=meta.get("due_at") if owner==ATTENDANT else _date(data.get("due_at"))
                key=ayari.assignment_key(data.get("assignment_key")) if assigning else None
                if key:
                    digest=ayari.assignment_hash({"title":title,"note":note,"priority":priority,"metadata":meta})
                    previous=conn.execute("""SELECT request_hash,task_id FROM work_task_assignment_keys
                        WHERE supervisor=? AND key=?""",(agent,key)).fetchone()
                    if previous:
                        if previous["request_hash"]!=digest:
                            raise ValueError("Этот идентификатор уже использован для другого поручения")
                        existing=conn.execute(f"""SELECT {ayari.SUMMARY_FIELDS} FROM work_tasks
                             WHERE id=? AND agent=? AND assigned_by=?""",(previous["task_id"],ATTENDANT,agent)).fetchone()
                        if existing is None:
                            raise ValueError("Поручение уже было создано и удалено; повтор не создаёт новую задачу")
                        return self._task(existing,now,conn,private=False)
                # Explicit user-created local task; no model/network calls.
                item=conn.execute("""INSERT INTO work_tasks(agent,title,note,due_at,priority,status,
                    created_at,updated_at,assigned_by,assigned_at)
                    VALUES(?,?,?,?,?,'open',?,?,?,?)""",
                    (owner,title,note,due,priority,stamp,stamp,agent if assigning else None,
                     stamp if assigning else None)).lastrowid
                if owner==ATTENDANT:
                    ayari.set_fields(conn,item,meta)
                    row=dict(self._owned(conn,"work_tasks",owner,item))
                    ayari.rebuild_reminders(conn,item,row)
                    if row["repeat"]!="none":
                        series=ayari.start_series(conn,item,row,stamp)
                        horizon=ayari.anchor_day(row)+timedelta(days=ayari.EXPANSION_WINDOW)
                        ayari.record_event(conn,"created",None,self._owned(conn,"work_tasks",owner,item),stamp)
                        ayari.expand_series(conn,horizon,now,series)
                    else:
                        ayari.record_event(conn,"created",None,self._owned(conn,"work_tasks",owner,item),stamp)
                if key:
                    conn.execute("""INSERT INTO work_task_assignment_keys(supervisor,key,request_hash,task_id)
                        VALUES(?,?,?,?)""",(agent,key,digest,item))
                if assigning:
                    row=conn.execute(f"""SELECT {ayari.SUMMARY_FIELDS} FROM work_tasks
                        WHERE id=? AND agent=? AND assigned_by=?""",(item,ATTENDANT,agent)).fetchone()
                    return self._task(row,now,conn,private=False)
                return self._task(self._owned(conn,"work_tasks",owner,item),now,conn)
            if action in ("task_update","task_delete"):
                item=_id(data)
                row=self._owned(conn,"work_tasks",agent,item)
                if action=="task_delete":
                    if set(data)-{"action","id"}:
                        raise ValueError("Неизвестный параметр удаления")
                    if agent==ATTENDANT:
                        return trash.move_to_trash(conn,row,stamp)
                    # Other agents retain the existing hard-delete behavior.
                    conn.execute("DELETE FROM work_task_reminders WHERE task_id=?", (item,))
                    conn.execute("DELETE FROM work_tasks WHERE id=? AND agent=?", (item,agent))
                    return {"deleted":item}
                allowed={"action","id","title","note","due_at","priority","status"}
                if agent==ATTENDANT:
                    allowed|=ayari.EXTRA_FIELDS|{"actual_minutes","expected_start_at","expected_duration_minutes","expected_updated_at","expected_status"}
                if set(data)-allowed:
                    raise ValueError("Неизвестный параметр задачи")
                if agent==ATTENDANT:
                    _check_expected_task(row,data)
                title = _text(data.get("title",row["title"]),"Название",200)
                note = _text(data.get("note",row["note"]),"Заметка",2000,empty=True)
                priority = _priority(data.get("priority",row["priority"]))
                status = _status(data.get("status",row["status"]))
                completed=(row["completed_at"] if row["status"]=="done" else stamp) if status=="done" else None
                old=dict(row)
                meta=ayari.metadata(conn,data,row,text_validator=_text,date_validator=_date,
                                    url_validator=_safe_url) if agent==ATTENDANT else {}
                due=meta.get("due_at") if agent==ATTENDANT else _date(data.get("due_at",row["due_at"]))
                if agent==ATTENDANT:
                    meta.update(ayari.completion_evidence(old,status,data,stamp))
                update_stamp=now.astimezone(timezone.utc).isoformat(timespec="microseconds")
                conn.execute("""UPDATE work_tasks SET title=?,note=?,due_at=?,priority=?,status=?,updated_at=?,completed_at=?
                    WHERE id=? AND agent=?""",(title,note,due,priority,status,update_stamp,completed,item,agent))
                if agent==ATTENDANT:
                    if old.get("series_id") and (any(meta[k]!=old.get(k) for k in meta) or
                        (title,note,priority,status)!=(old["title"],old["note"],old["priority"],old["status"])):
                        meta["occurrence_modified"]=1
                    ayari.set_fields(conn,item,meta)
                    updated=dict(self._owned(conn,"work_tasks",agent,item))
                    if ayari.reminder_signature(old)!=ayari.reminder_signature(updated):
                        ayari.rebuild_reminders(conn,item,updated)
                    if updated["repeat"]!="none" and not updated["series_id"]:
                        series=ayari.start_series(conn,item,updated,stamp)
                        ayari.expand_series(conn,ayari.anchor_day(updated)+timedelta(days=ayari.EXPANSION_WINDOW),now,series)
                    ayari.record_event(conn,"updated",old,self._owned(conn,"work_tasks",agent,item),stamp)
                return self._task(self._owned(conn,"work_tasks",agent,item),now,conn)
            if action == "finding_add":
                title = _text(data.get("title"),"Заголовок",400)
                url = _safe_url(data.get("url"))
                source = _text(data.get("source"),"Источник",100)
                date = _text(data.get("date",""),"Дата",100,empty=True)
                excerpt = _text(data.get("excerpt",""),"Отрывок",2000,empty=True)
                item=conn.execute("""INSERT INTO work_findings(agent,title,url,source,date,excerpt,created_at)
                    VALUES(?,?,?,?,?,?,?)""",(agent,title,url,source,date,excerpt,stamp)).lastrowid
                return dict(self._owned(conn,"work_findings",agent,item)) | {"verified":False}
            if action == "finding_delete":
                item=_id(data)
                self._owned(conn,"work_findings",agent,item)
                conn.execute("DELETE FROM work_findings WHERE id=? AND agent=?",(item,agent))
                return {"deleted":item}
        raise ValueError("Неизвестное действие")

    @staticmethod
    def _calendar_access(agent):
        _agent(agent)
        if agent != ATTENDANT:
            raise ValueError("Календарь личной горничной доступен только Аяри")

    @staticmethod
    def _calendar_bounds(start, length, tz):
        begin=datetime.combine(start,datetime.min.time(),tzinfo=tz)
        return _iso(begin),_iso(begin+timedelta(days=length))

    @staticmethod
    def _group_filter(where,args,group):
        _calendar_group(group)
        if group!="all":
            return where+" AND calendar_group=?",tuple(args)+(group,)
        return where,tuple(args)

    def _calendar_filter(self,start,length,tz,calendar_group="all"):
        begin,end=self._calendar_bounds(start,length,tz)
        where="""agent=? AND ((all_day_date IS NOT NULL AND all_day_date>=? AND all_day_date<?)
                  OR (all_day_date IS NULL AND COALESCE(start_at,due_at)>=? AND COALESCE(start_at,due_at)<?))"""
        return self._group_filter(where,(ATTENDANT,start.isoformat(),(start+timedelta(days=length)).isoformat(),begin,end),calendar_group)

    def _calendar_counts(self,conn,start,length,tz,offset_minutes,calendar_group="all"):
        # A single scoped aggregate query for the entire requested period.
        where,args=self._calendar_filter(start,length,tz,calendar_group)
        rows=conn.execute(f"""SELECT COALESCE(all_day_date,date(COALESCE(start_at,due_at),?)) AS day,
                   COUNT(*) AS count,SUM(status IN ('open','in_progress')) AS active_count,
                   SUM(status='done') AS done_count,SUM(status='cancelled') AS cancelled_count
                FROM work_tasks WHERE {where} GROUP BY day""",(f"{offset_minutes:+d} minutes",*args)).fetchall()
        return {r["day"]:{"count":r["count"],"active_count":r["active_count"],
                         "done_count":r["done_count"],"cancelled_count":r["cancelled_count"]} for r in rows}

    @staticmethod
    def _calendar_day(day,counts):
        key=day.isoformat()
        return {"date":key, **counts.get(key,{"count":0,"active_count":0,"done_count":0,"cancelled_count":0}),
                "production":production_day(day)}

    def _calendar_queues(self,conn,now,details,calendar_group="all"):
        where,base_args=self._group_filter("agent=? AND status IN ('open','in_progress')",(ATTENDANT,),calendar_group)
        undated_count=conn.execute(f"""SELECT COUNT(*) FROM work_tasks WHERE {where}
                AND due_at IS NULL AND all_day_date IS NULL""",base_args).fetchone()[0]
        args=base_args+(now.astimezone(ayari.LOCAL).date().isoformat(),_iso(now))
        overdue_where="""((all_day_date IS NOT NULL AND all_day_date<?) OR
                          (all_day_date IS NULL AND due_at IS NOT NULL AND due_at<?))"""
        overdue_count=conn.execute(f"""SELECT COUNT(*) FROM work_tasks WHERE {where}
                AND {overdue_where}""",args).fetchone()[0]
        result={"undated_count":undated_count,"overdue_count":overdue_count}
        if details:
            undated_rows=conn.execute(f"""SELECT {_CALENDAR_FIELDS} FROM work_tasks WHERE {where}
                    AND due_at IS NULL AND all_day_date IS NULL ORDER BY CASE priority WHEN 'high' THEN 0
                    WHEN 'normal' THEN 1 ELSE 2 END,id DESC LIMIT ?""",
                    base_args+(CALENDAR_QUEUE_LIMIT,)).fetchall()
            overdue_rows=conn.execute(f"""SELECT {_CALENDAR_FIELDS} FROM work_tasks WHERE {where}
                    AND {overdue_where} ORDER BY COALESCE(all_day_date,due_at),id LIMIT ?""",
                    args+(CALENDAR_QUEUE_LIMIT,)).fetchall()
            undated=[self._task(r,now,conn) for r in undated_rows]
            overdue=[self._task(r,now,conn) for r in overdue_rows]
            result.update(undated=undated,overdue=overdue)
        return result

    def _calendar_range(self,start,length,now,tz,offset_minutes,view,day_limit,total_limit,calendar_group="all"):
        days=[]
        remaining=total_limit
        truncated=False
        with self.db() as conn:
            # One read snapshot keeps aggregate counts and details consistent.
            conn.execute("BEGIN IMMEDIATE")
            expansion=ayari.expand_series(conn,start+timedelta(days=length-1+(offset_minutes<600)),now)
            counts=self._calendar_counts(conn,start,length,tz,offset_minutes,calendar_group)
            for n in range(length):
                day=start+timedelta(days=n)
                item=self._calendar_day(day,counts)
                take=min(day_limit,remaining)
                rows=[]
                if take and item["count"]:
                    where,args=self._calendar_filter(day,1,tz,calendar_group)
                    rows=conn.execute(f"""SELECT {_CALENDAR_FIELDS} FROM work_tasks WHERE {where}
                        ORDER BY all_day_date IS NULL,COALESCE(start_at,due_at),id LIMIT ?""",args+(take,)).fetchall()
                item["tasks"]=[self._task(r,now,conn) for r in rows]
                item["truncated"]=item["count"]>len(rows)
                remaining-=len(rows)
                truncated=truncated or item["truncated"]
                days.append(item)
            queues=self._calendar_queues(conn,now,details=True,calendar_group=calendar_group)
            spanning={}
            if view=="week":
                begin,_=self._calendar_bounds(start,length,tz)
                where="""agent=? AND all_day_date IS NULL AND start_at IS NOT NULL
                         AND duration_minutes IS NOT NULL AND start_at<? AND due_at>?"""
                where,args=self._group_filter(where,(ATTENDANT,begin,begin),calendar_group)
                count=conn.execute(f"SELECT COUNT(*) FROM work_tasks WHERE {where}",args).fetchone()[0]
                rows=conn.execute(f"""SELECT {_CALENDAR_FIELDS} FROM work_tasks WHERE {where}
                       ORDER BY start_at,id LIMIT 100""",args).fetchall()
                spanning={"spanning_tasks":[self._task(r,now,conn) for r in rows],
                          "spanning_count":count,"spanning_truncated":count>len(rows)}
            truncated=(truncated or queues["undated_count"]>len(queues["undated"])
                       or queues["overdue_count"]>len(queues["overdue"]))
        end=start+timedelta(days=length-1)
        return {"view":view,"calendar_group":calendar_group,"start_date":start.isoformat(),"end_date":end.isoformat(),
                "offset_minutes":offset_minutes,"today":now.astimezone(tz).date().isoformat(),
                "days":days,"task_count":sum(d["count"] for d in days),
                "active_count":sum(d["active_count"] for d in days),
                "done_count":sum(d["done_count"] for d in days),
                "cancelled_count":sum(d["cancelled_count"] for d in days),
                "production":production_summary(start,end),**queues,**spanning,"truncated":truncated,
                "recurrence_pending":expansion["pending"],"note":_CALENDAR_NOTE}

    def calendar(self, agent, start_date=None, offset_minutes=600, calendar_group="all"):
        self._calendar_access(agent)
        calendar_group=_calendar_group(calendar_group)
        tz=_offset(offset_minutes)
        now=_now()
        today=now.astimezone(tz).date()
        start=_calendar_start(start_date,today)
        return self._calendar_range(start,7,now,tz,offset_minutes,"week",
                                    CALENDAR_DAY_LIMIT,CALENDAR_DAY_LIMIT*7,calendar_group)

    def calendar_month(self,agent,year=None,month=None,offset_minutes=600,calendar_group="all"):
        self._calendar_access(agent)
        calendar_group=_calendar_group(calendar_group)
        tz=_offset(offset_minutes)
        now=_now()
        today=now.astimezone(tz).date()
        year=_calendar_year_value(year,today)
        month=_calendar_month_value(month,today)
        start=date(year,month,1)
        length=_calendar.monthrange(year,month)[1]
        result=self._calendar_range(start,length,now,tz,offset_minutes,"month",
                                    CALENDAR_MONTH_DAY_LIMIT,CALENDAR_MONTH_TOTAL_LIMIT,calendar_group)
        result.update(year=year,month=month)
        if result["truncated"]:
            result["note"]+=" Часть подробностей скрыта по лимиту; количества полные. Откройте нужную неделю."
        return result

    def calendar_year(self,agent,year=None,offset_minutes=600,calendar_group="all"):
        self._calendar_access(agent)
        calendar_group=_calendar_group(calendar_group)
        tz=_offset(offset_minutes)
        now=_now()
        today=now.astimezone(tz).date()
        year=_calendar_year_value(year,today)
        start=date(year,1,1)
        end=date(year,12,31)
        length=(end-start).days+1
        with self.db() as conn:
            conn.execute("BEGIN IMMEDIATE")
            expansion=ayari.expand_series(conn,start+timedelta(days=length-1+(offset_minutes<600)),now)
            counts=self._calendar_counts(conn,start,length,tz,offset_minutes,calendar_group)
            queues=self._calendar_queues(conn,now,details=False,calendar_group=calendar_group)
        months=[]
        for month in range(1,13):
            first=date(year,month,1)
            last=date(year,month,_calendar.monthrange(year,month)[1])
            days=[self._calendar_day(first+timedelta(days=n),counts)
                  for n in range((last-first).days+1)]
            months.append({"month":month,"start_date":first.isoformat(),"end_date":last.isoformat(),
                           "task_count":sum(d["count"] for d in days),
                           "active_count":sum(d["active_count"] for d in days),
                           "done_count":sum(d["done_count"] for d in days),
                           "cancelled_count":sum(d["cancelled_count"] for d in days),
                           "production":production_summary(first,last),"days":days})
        return {"view":"year","calendar_group":calendar_group,"year":year,"start_date":start.isoformat(),"end_date":end.isoformat(),
                "today":today.isoformat(),"offset_minutes":offset_minutes,"months":months,
                "task_count":sum(m["task_count"] for m in months),
                "active_count":sum(m["active_count"] for m in months),
                "done_count":sum(m["done_count"] for m in months),
                "cancelled_count":sum(m["cancelled_count"] for m in months),
                **queues,"production":production_summary(start,end),"truncated":False,
                "recurrence_pending":expansion["pending"],
                "note":_CALENDAR_NOTE+" Годовой обзор содержит только количества задач, подробности в месяце или неделе."}

    def report(self,agent,period,offset_minutes=600):
        _agent(agent)
        if period not in ("morning","evening"):
            raise ValueError("Выберите утренний или вечерний доклад")
        now = _now()
        local = now.astimezone(_offset(offset_minutes))
        start=local.replace(hour=0,minute=0,second=0,microsecond=0)
        end=start+timedelta(days=1)
        with self.db() as conn:
            rows=conn.execute("""SELECT * FROM work_tasks WHERE agent=? AND status IN ('open','in_progress')
                ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
                (all_day_date IS NULL AND due_at IS NULL),COALESCE(all_day_date,due_at),id DESC LIMIT 8""",(agent,)).fetchall()
            counts=conn.execute("""SELECT COUNT(*) AS open,
                SUM((all_day_date IS NOT NULL AND all_day_date<?) OR
                    (all_day_date IS NULL AND due_at IS NOT NULL AND due_at<?)) AS overdue
                FROM work_tasks WHERE agent=? AND status IN ('open','in_progress')""",(now.astimezone(ayari.LOCAL).date().isoformat(),_iso(now),agent)).fetchone()
            completed=conn.execute("""SELECT COUNT(*) FROM work_tasks WHERE agent=? AND status='done'
                AND completed_at>=? AND completed_at<?""",(agent,_iso(start),_iso(end))).fetchone()[0]
            document_count=conn.execute("SELECT COUNT(*) FROM work_documents WHERE agent=?",(agent,)).fetchone()[0]
            finding_count=conn.execute("SELECT COUNT(*) FROM work_findings WHERE agent=?",(agent,)).fetchone()[0]
            overview=self._overview(conn,now) if agent=="empress" else []
            assigned=[]
            assigned_open=0
            if agent in SUPERVISORS:
                assigned_open=conn.execute("""SELECT COUNT(*) FROM work_tasks
                    WHERE agent=? AND assigned_by=? AND status IN ('open','in_progress')""",
                    (ATTENDANT,agent)).fetchone()[0]
                assigned=[dict(r) for r in conn.execute("""SELECT title,status,due_at
                    FROM work_tasks WHERE agent=? AND assigned_by=?
                    ORDER BY status IN ('open','in_progress') DESC,due_at IS NULL,due_at,id DESC LIMIT 8""",
                    (ATTENDANT,agent))]
        names={"empress":"Аурэйя","elder":"Сэйра","younger":"Мию","attendant":"Аяри"}
        tasks=[self._task(r,now) for r in rows]
        label="Утренний доклад" if period=="morning" else "Вечернее письмо"
        lines=[f"{label} · {local.date().isoformat()} · {names[agent]}",
               f"Открытых дел: {counts['open']}. Просрочено: {counts['overdue'] or 0}. Завершено сегодня: {completed}.",
               f"Документов в личном архиве: {document_count}. Сохранённых находок: {finding_count}."]
        if tasks:
            lines.append("Ближайшие дела:")
            for t in tasks:
                due=t.get("all_day_date") or (datetime.fromisoformat(t["due_at"]).astimezone(local.tzinfo).strftime("%d.%m %H:%M") if t["due_at"] else "без срока")
                lines.append(f"• {t['title']} ({due}{', просрочено' if t['overdue'] else ''})")
        else:
            lines.append("Открытых дел пока нет.")
        if assigned:
            lines.append(f"Мои поручения Аяри (открыто: {assigned_open}):")
            labels={"open":"открыто","in_progress":"в работе","done":"выполнено","cancelled":"отменено"}
            lines.extend(f"• {t['title']} ({labels.get(t['status'],t['status'])})" for t in assigned)
        if overview:
            lines.append("Двор (только статистика):")
            lines.extend(f"• {names[o['agent']]}: {o['open']} открыто, {o['overdue']} просрочено." for o in overview)
        return {"period":period,"date":local.date().isoformat(),"text":"\n".join(lines),"draft":True,
                "completed_today":completed,"open":counts["open"],"overdue":counts["overdue"] or 0,
                "note":"Локальный черновик по фактическим записям. Не отправлен; автоматического фонового запуска нет."}

    @staticmethod
    def _network(url):
        # URLs are constructed below from fixed HTTPS providers only.
        parsed=urllib.parse.urlsplit(url)
        if parsed.scheme!="https" or parsed.hostname not in (
                "ru.wikipedia.org","api.crossref.org","api.github.com","api.gdeltproject.org"):
            raise ValueError("Запрещённый источник")
        req=urllib.request.Request(url,headers={"User-Agent":"Aureiya-local/0.1",
                                                "Accept":"application/json"})
        opener=urllib.request.build_opener(_NoRedirect())
        try:
            with opener.open(req,timeout=8) as response:
                raw=response.read(NETWORK_LIMIT+1)
            if len(raw)>NETWORK_LIMIT:
                raise ValueError("Ответ источника слишком велик")
            return json.loads(raw.decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError, RecursionError):
            raise ValueError("Не удалось получить данные источника. Попробуйте позже.") from None

    def search_public(self, query, source):
        query=_text(query,"Запрос",300)
        if source not in SOURCES:
            raise ValueError("Неизвестный источник")
        def url(base, params):
            return base+"?"+urllib.parse.urlencode(params)
        if source=="wikipedia":
            payload=self._network(url("https://ru.wikipedia.org/w/api.php",
                {"action":"query","list":"search","srsearch":query,"srlimit":5,"format":"json"}))
            query_data=payload.get("query") if isinstance(payload,dict) else None
            if not isinstance(query_data,dict) or not isinstance(query_data.get("search"),list):
                raise ValueError("Источник не вернул ожидаемый список результатов.")
            raw=query_data["search"]
            def convert(r):
                title=_strip_markup(r.get("title"),400)
                pid=r.get("pageid")
                if type(pid) is not int or pid<1:
                    return None
                return title,f"https://ru.wikipedia.org/?curid={pid}",r.get("timestamp",""),_strip_markup(r.get("snippet"))
        elif source=="crossref":
            payload=self._network(url("https://api.crossref.org/works",
                {"query":query,"rows":5,"select":"title,DOI,URL,published,abstract"}))
            message=payload.get("message") if isinstance(payload,dict) else None
            if not isinstance(message,dict) or not isinstance(message.get("items"),list):
                raise ValueError("Источник не вернул ожидаемый список результатов.")
            raw=message["items"]
            def convert(r):
                ts=r.get("title")
                title=_strip_markup(ts[0],400) if isinstance(ts,list) and ts else ""
                d=r.get("published",{}).get("date-parts",[])
                date="-".join(str(x) for x in d[0]) if isinstance(d,list) and d and isinstance(d[0],list) else ""
                return title,r.get("URL",""),date,_strip_markup(r.get("abstract"))
        elif source=="github":
            payload=self._network(url("https://api.github.com/search/repositories",
                {"q":query,"sort":"updated","order":"desc","per_page":5}))
            if not isinstance(payload,dict) or not isinstance(payload.get("items"),list):
                raise ValueError("Источник не вернул ожидаемый список результатов.")
            raw=payload["items"]
            def convert(r):
                return (_strip_markup(r.get("full_name"),400),r.get("html_url",""),
                        r.get("updated_at",""),_strip_markup(r.get("description")))
        else:
            payload=self._network(url("https://api.gdeltproject.org/api/v2/doc/doc",
                {"query":query,"mode":"artlist","format":"json","maxrecords":5,"timespan":"7d","sort":"datedesc"}))
            if not isinstance(payload,dict) or not isinstance(payload.get("articles"),list):
                raise ValueError("Источник не вернул ожидаемый список результатов.")
            raw=payload["articles"]
            def convert(r):
                return (_strip_markup(r.get("title"),400),r.get("url",""),
                        r.get("seendate",""),_strip_markup(r.get("domain")))
        if not isinstance(raw,list):
            return []
        results=[]
        for row in raw[:5]:
            if not isinstance(row,dict):
                continue
            try:
                item=convert(row)
                if not item:
                    continue
                title,link,date,excerpt=item
                if not title:
                    continue
                link=_safe_url(link)
                date=_strip_markup(date,100)
                results.append({"title":title,"url":link,"source":source,"date":date,
                                "excerpt":excerpt,"verified":False})
            except (ValueError,TypeError,AttributeError,IndexError):
                continue
        return results
