"""Local task metadata, recurrence and in-app reminders for Аяри."""
from __future__ import annotations

import calendar
import hashlib
import json
import re
import uuid
from datetime import date, datetime, timedelta, timezone

ATTENDANT = "attendant"
LOCAL = timezone(timedelta(hours=10))
CATEGORIES = ("none","personal","work","home","shopping","health","study","other")
CALENDAR_GROUPS = ("personal","work","family")
EVIDENCE_DEFAULTS = {
    "calendar_group":"personal","actual_minutes":None,"completion_verified":0,
    "completed_due_at":None,"completed_all_day_date":None,"completed_start_at":None,
    "completed_planned_minutes":None,"completed_category":None,
    "completed_calendar_group":None,"completion_recorded_at":None,
}
COMPLETION_FIELDS = tuple(k for k in EVIDENCE_DEFAULTS if k!="calendar_group")
EVENT_FIELDS = ("status","due_at","all_day_date","start_at","duration_minutes","category",
                "calendar_group","priority","completed_at",*COMPLETION_FIELDS)
REPEATS = ("none","daily","weekly","monthly")
EXTRA_FIELDS = frozenset(("all_day_date","start_at","duration_minutes","category",
                          "reminder_minutes","checklist","document_ids","links","repeat","repeat_until","calendar_group"))
COLUMN_DEFS = {
    "all_day_date": "TEXT", "start_at": "TEXT", "duration_minutes": "INTEGER",
    "category": "TEXT NOT NULL DEFAULT 'none'", "reminder_minutes_json": "TEXT NOT NULL DEFAULT '[]'",
    "checklist_json": "TEXT NOT NULL DEFAULT '[]'", "document_ids_json": "TEXT NOT NULL DEFAULT '[]'",
    "links_json": "TEXT NOT NULL DEFAULT '[]'", "repeat": "TEXT NOT NULL DEFAULT 'none'",
    "repeat_until": "TEXT", "series_id": "TEXT", "occurrence_key": "TEXT",
    "occurrence_modified": "INTEGER NOT NULL DEFAULT 0",
    "calendar_group": "TEXT NOT NULL DEFAULT 'personal'",
    "actual_minutes": "INTEGER", "completion_verified": "INTEGER NOT NULL DEFAULT 0",
    "completed_due_at": "TEXT", "completed_all_day_date": "TEXT", "completed_start_at": "TEXT",
    "completed_planned_minutes": "INTEGER", "completed_category": "TEXT",
    "completed_calendar_group": "TEXT", "completion_recorded_at": "TEXT",
}
META_COLUMNS = tuple(COLUMN_DEFS)
PUBLIC_META = ("all_day_date","start_at","duration_minutes")
FULL_FIELDS = """id,title,note,due_at,priority,status,created_at,updated_at,completed_at,
                 assigned_by,assigned_at,""" + ",".join(META_COLUMNS)
SUMMARY_FIELDS = """id,title,due_at,priority,status,created_at,updated_at,completed_at,
                    assigned_by,assigned_at,all_day_date,start_at,duration_minutes,calendar_group"""
MAX_EXPANSION = 500
MAX_PER_SERIES = 366
EXPANSION_WINDOW = 30
NOTIFICATION_LIMIT = 100


def iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def local_date(value):
    return datetime.fromisoformat(value).astimezone(LOCAL).date()


def calendar_date(value):
    if value is None or value == "":
        return None
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}",value):
        raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД")
    try:
        result=date.fromisoformat(value)
        if not 1900<=result.year<=2200:
            raise ValueError()
    except ValueError:
        raise ValueError("Неверная дата задачи") from None
    return result.isoformat()


def encode(value):
    return json.dumps(value,ensure_ascii=False,separators=(",",":"),sort_keys=True)


def decode(value):
    try:
        result=json.loads(value or "[]")
        return result if isinstance(result,list) else []
    except (ValueError,TypeError):
        return []


def migrate(conn,now=None):
    """Call inside an IMMEDIATE transaction after creating work_tasks."""
    columns={r["name"] for r in conn.execute("PRAGMA table_info(work_tasks)")}
    for name,definition in COLUMN_DEFS.items():
        if name not in columns:
            conn.execute(f"ALTER TABLE work_tasks ADD COLUMN {name} {definition}")
    conn.execute("""CREATE TABLE IF NOT EXISTS work_task_series(
        id TEXT PRIMARY KEY, anchor_date TEXT NOT NULL, anchor_start TEXT, anchor_due TEXT,
        anchor_all_day TEXT, frequency TEXT NOT NULL, until_date TEXT,
        template_json TEXT NOT NULL, next_index INTEGER NOT NULL DEFAULT 1,
        active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
        exhausted INTEGER NOT NULL DEFAULT 0)""")
    series_columns={r["name"] for r in conn.execute("PRAGMA table_info(work_task_series)")}
    if "exhausted" not in series_columns:
        conn.execute("ALTER TABLE work_task_series ADD COLUMN exhausted INTEGER NOT NULL DEFAULT 0")
    conn.execute("""CREATE UNIQUE INDEX IF NOT EXISTS work_task_occurrence
        ON work_tasks(series_id,occurrence_key) WHERE series_id IS NOT NULL""")
    conn.execute("""CREATE INDEX IF NOT EXISTS work_task_day_idx
        ON work_tasks(agent,all_day_date,start_at,due_at)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS work_task_group_idx
        ON work_tasks(agent,calendar_group,status,all_day_date,start_at,due_at)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS work_task_reminders(
        id TEXT PRIMARY KEY, task_id INTEGER NOT NULL, trigger_at TEXT NOT NULL,
        reminder_minutes INTEGER NOT NULL, acknowledged_at TEXT)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS work_task_reminders_due
        ON work_task_reminders(acknowledged_at,trigger_at,task_id)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS work_task_assignment_keys(
        supervisor TEXT NOT NULL, key TEXT NOT NULL, request_hash TEXT NOT NULL,
        task_id INTEGER NOT NULL, PRIMARY KEY(supervisor,key))""")
    # Minimal local task evidence. Baseline records existing *observed* state
    # at migration time; never replay guessed earlier deadlines or completions.
    conn.execute("""CREATE TABLE IF NOT EXISTS work_task_events(
        id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER NOT NULL,
        recorded_at TEXT NOT NULL, kind TEXT NOT NULL, before_json TEXT, after_json TEXT)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS work_task_events_time
        ON work_task_events(recorded_at,id)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS work_task_events_task
        ON work_task_events(task_id,id)""")
    conn.execute("""CREATE TABLE IF NOT EXISTS work_task_event_meta(
        key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
    if not conn.execute("SELECT 1 FROM work_task_event_meta WHERE key='tracking_started_at'").fetchone():
        stamp=iso(now or datetime.now(timezone.utc))
        conn.execute("INSERT INTO work_task_event_meta(key,value) VALUES('tracking_started_at',?)",(stamp,))
        for row in conn.execute("SELECT * FROM work_tasks WHERE agent=? ORDER BY id",(ATTENDANT,)):
            record_event(conn,"observed",None,row,stamp)


def _event_state(row):
    if row is None:
        return None
    item=dict(row)
    result={k:item.get(k,EVIDENCE_DEFAULTS.get(k)) for k in EVENT_FIELDS}
    checklist=decode(item.get("checklist_json"))
    result["checklist_count"]=len(checklist)
    result["checklist_done"]=sum(isinstance(x,dict) and x.get("done") is True for x in checklist)
    return result


def record_event(conn,kind,before,after,stamp):
    """Record actual own-task evidence only, without titles, notes or links."""
    row=dict(after if after is not None else before)
    if row.get("agent")!=ATTENDANT:
        return
    old,new=_event_state(before),_event_state(after)
    if kind=="updated" and old==new:
        return
    conn.execute("""INSERT INTO work_task_events(task_id,recorded_at,kind,before_json,after_json)
        VALUES(?,?,?,?,?)""",(row["id"],stamp,kind,encode(old) if old is not None else None,
                                 encode(new) if new is not None else None))


def completion_evidence(old,status,data,stamp):
    """Snapshot pre-transition schedule on explicit new completion only."""
    supplied="actual_minutes" in data
    actual=data.get("actual_minutes")
    if supplied and actual is not None and (type(actual) is not int or not 0<=actual<=10080):
        raise ValueError("Фактическое время должно быть целым числом от 0 до 10080 минут")
    if status!="done":
        if supplied and actual is not None:
            raise ValueError("Фактическое время можно указать только для выполненной задачи")
        # A reopened/cancelled row no longer describes its prior completion.
        # The event ledger retains that previous observed evidence.
        return {k:EVIDENCE_DEFAULTS[k] for k in COMPLETION_FIELDS}
    if old["status"]=="done":
        # Later edits and explicit actual time never rewrite original plan.
        result={k:old.get(k,EVIDENCE_DEFAULTS[k]) for k in COMPLETION_FIELDS}
        if supplied:
            result["actual_minutes"]=actual
        return result
    return {"actual_minutes":actual if supplied else None,"completion_verified":1,
            "completed_due_at":old.get("due_at"),"completed_all_day_date":old.get("all_day_date"),
            "completed_start_at":old.get("start_at"),"completed_planned_minutes":old.get("duration_minutes"),
            "completed_category":old.get("category"),"completed_calendar_group":old.get("calendar_group","personal"),
            "completion_recorded_at":stamp}


def metadata(conn,data,row,*,text_validator,date_validator,url_validator,allow_docs=True):
    """Validate all schedule variants and explicit metadata updates."""
    old=dict(row) if row is not None else {}
    result={}
    result["all_day_date"]=calendar_date(data.get("all_day_date",old.get("all_day_date")))
    result["start_at"]=date_validator(data.get("start_at",old.get("start_at")))
    duration=data.get("duration_minutes",old.get("duration_minutes"))
    if duration is not None and (type(duration) is not int or not 1<=duration<=10080):
        raise ValueError("Длительность должна быть целым числом от 1 до 10080 минут")
    result["duration_minutes"]=duration
    due=date_validator(data.get("due_at",old.get("due_at")))
    if result["all_day_date"]:
        if due is not None or result["start_at"] is not None or duration is not None:
            raise ValueError("Задача на весь день не должна содержать время или длительность")
    elif result["start_at"] is not None or duration is not None:
        if result["start_at"] is None or duration is None:
            raise ValueError("Укажите время начала и длительность вместе")
        computed=iso(datetime.fromisoformat(result["start_at"])+timedelta(minutes=duration))
        if "due_at" in data and due is not None and due != computed:
            raise ValueError("Срок не совпадает с временем начала и длительностью")
        due=computed
    result["due_at"]=due
    category=data.get("category",old.get("category","none"))
    if category not in CATEGORIES:
        raise ValueError("Неизвестная категория")
    result["category"]=category
    group=data.get("calendar_group",old.get("calendar_group","personal"))
    if group not in CALENDAR_GROUPS:
        raise ValueError("Неизвестный календарь")
    result["calendar_group"]=group
    reminders=data.get("reminder_minutes",decode(old.get("reminder_minutes_json")))
    if (not isinstance(reminders,list) or len(reminders)>5 or
        any(type(x) is not int or not 0<=x<=10080 for x in reminders) or len(set(reminders))!=len(reminders)):
        raise ValueError("До пяти разных напоминаний от 0 до 10080 минут")
    if reminders and (not due or result["all_day_date"]):
        raise ValueError("Для напоминания требуется точное время задачи")
    result["reminder_minutes_json"]=encode(sorted(reminders))
    checklist=data.get("checklist",decode(old.get("checklist_json")))
    if not isinstance(checklist,list) or len(checklist)>20:
        raise ValueError("До 20 пунктов чек-листа")
    items=[]
    for item in checklist:
        if not isinstance(item,dict) or set(item)!={"text","done"} or type(item["done"]) is not bool:
            raise ValueError("Неверный пункт чек-листа")
        items.append({"text":text_validator(item["text"],"Пункт",200),"done":item["done"]})
    result["checklist_json"]=encode(items)
    docs=data.get("document_ids",decode(old.get("document_ids_json")))
    if not allow_docs and "document_ids" in data and docs:
        raise ValueError("Можно привязать только документы из личного архива Аяри")
    if (not isinstance(docs,list) or len(docs)>8 or any(type(x) is not int or x<1 for x in docs)
            or len(set(docs))!=len(docs)):
        raise ValueError("До восьми различных документов")
    # Explicit new selections require current owned records; preserving a
    # deleted reference is harmless and shown as unavailable.
    old_docs=decode(old.get("document_ids_json"))
    for item in docs:
        if item not in old_docs and not conn.execute("SELECT id FROM work_documents WHERE id=? AND agent=?",
                                                     (item,ATTENDANT)).fetchone():
            raise ValueError("Документ не найден в личном архиве Аяри")
    result["document_ids_json"]=encode(docs)
    links=data.get("links",decode(old.get("links_json")))
    if not isinstance(links,list) or len(links)>8:
        raise ValueError("До восьми ссылок")
    result_links=[]
    for item in links:
        if not isinstance(item,dict) or set(item)!={"title","url"}:
            raise ValueError("Неверная ссылка задачи")
        result_links.append({"title":text_validator(item["title"],"Название ссылки",200),
                             "url":url_validator(item["url"])})
    result["links_json"]=encode(result_links)
    frequency=data.get("repeat",old.get("repeat","none"))
    until=calendar_date(data.get("repeat_until",old.get("repeat_until")))
    if frequency not in REPEATS:
        raise ValueError("Неверное повторение задачи")
    if old.get("series_id"):
        if frequency!=old.get("repeat") or until!=old.get("repeat_until"):
            raise ValueError("Изменить серию нельзя: остановите будущие повторения и создайте новую")
        # A single occurrence can be moved even beyond the original until;
        # its immutable occurrence key prevents accidental recreation.
    elif frequency!="none":
        anchor=anchor_day(result)
        if anchor is None:
            raise ValueError("Для повторения укажите дату или точное время")
        if until and date.fromisoformat(until)<anchor:
            raise ValueError("Конец повторения раньше первого срока")
    elif until is not None:
        raise ValueError("Дата окончания возможна только у повторяющейся задачи")
    result.update(repeat=frequency,repeat_until=until)
    return result


def anchor_day(row):
    if row.get("all_day_date"):
        return date.fromisoformat(row["all_day_date"])
    stamp=row.get("start_at") or row.get("due_at")
    return local_date(stamp) if stamp else None


def set_fields(conn,task_id,fields):
    # All keys are internal whitelisted columns.
    allowed={"due_at",*META_COLUMNS}
    if set(fields)-allowed:
        raise RuntimeError("Неверное поле метаданных")
    keys=list(fields)
    conn.execute("UPDATE work_tasks SET "+",".join(f"{key}=?" for key in keys)+" WHERE agent=? AND id=?",
                 [fields[k] for k in keys]+[ATTENDANT,task_id])


def rebuild_reminders(conn,task_id,row):
    conn.execute("DELETE FROM work_task_reminders WHERE task_id=?", (task_id,))
    stamp=row.get("start_at") or row.get("due_at")
    if not stamp or row.get("all_day_date"):
        return
    base=datetime.fromisoformat(stamp)
    for minutes in decode(row.get("reminder_minutes_json")):
        trigger=iso(base-timedelta(minutes=minutes))
        conn.execute("""INSERT INTO work_task_reminders(id,task_id,trigger_at,reminder_minutes)
            VALUES(?,?,?,?)""",(str(uuid.uuid4()),task_id,trigger,minutes))


def reminder_signature(row):
    return (row.get("start_at") or row.get("due_at"),row.get("all_day_date"),
            row.get("reminder_minutes_json","[]"))


def result_row(row,now,conn=None,private=True):
    item=dict(row)
    if "all_day_date" in item and item["all_day_date"]:
        overdue=item["all_day_date"]<now.astimezone(LOCAL).date().isoformat()
    else:
        overdue=bool(item.get("due_at") and item["due_at"]<iso(now))
    item["overdue"]=item["status"] in ("open","in_progress") and overdue
    if private and "category" in item:
        for key in ("reminder_minutes","checklist","document_ids","links"):
            item[key]=decode(item.pop(key+"_json",None))
        item.pop("occurrence_modified",None)
        item["checklist_count"]=len(item["checklist"])
        item["checklist_done"]=sum(isinstance(x,dict) and x.get("done") is True for x in item["checklist"])
        item["checklist_percent"]=(round(100*item["checklist_done"]/item["checklist_count"])
                                   if item["checklist_count"] else None)
        item["completion_verified"]=bool(item.get("completion_verified"))
        active=False
        if conn is not None and item.get("series_id"):
            series=conn.execute("SELECT active,until_date FROM work_task_series WHERE id=?",(item["series_id"],)).fetchone()
            active=bool(series and series[0] and (not series[1] or series[1]>=now.astimezone(LOCAL).date().isoformat()))
        item["series_active"]=active
        documents=[]
        for doc_id in item["document_ids"]:
            doc=conn.execute("SELECT id,name,kind FROM work_documents WHERE agent=? AND id=?",
                             (ATTENDANT,doc_id)).fetchone() if conn is not None else None
            documents.append(dict(doc)|{"available":True} if doc is not None else
                             {"id":doc_id,"name":None,"kind":None,"available":False})
        item["linked_documents"]=documents
    return item


def _occurrence_date(anchor,frequency,index):
    if frequency=="daily":
        return anchor+timedelta(days=index)
    if frequency=="weekly":
        return anchor+timedelta(days=index*7)
    n=anchor.year*12+anchor.month-1+index
    year,month=divmod(n,12)
    return date(year,month+1,min(anchor.day,calendar.monthrange(year,month+1)[1]))


def start_series(conn,task_id,row,stamp):
    """Store an immutable series template and mark the first real occurrence."""
    row=dict(row)
    if row.get("repeat")=="none" or row.get("series_id"):
        return None
    anchor=anchor_day(row)
    if anchor is None:
        raise ValueError("Нужна дата повторения")
    series=str(uuid.uuid4())
    template={k:row[k] for k in ("title","note","priority","category","reminder_minutes_json",
        "checklist_json","document_ids_json","links_json","duration_minutes","assigned_by","assigned_at","calendar_group")}
    # Each new occurrence begins with a fresh checklist.
    template["checklist_json"]=encode([dict(x,done=False) for x in decode(template["checklist_json"])])
    conn.execute("""INSERT INTO work_task_series(id,anchor_date,anchor_start,anchor_due,anchor_all_day,
        frequency,until_date,template_json,created_at) VALUES(?,?,?,?,?,?,?,?,?)""",
        (series,anchor.isoformat(),row["start_at"],row["due_at"],row["all_day_date"],row["repeat"],
         row["repeat_until"],encode(template),stamp))
    set_fields(conn,task_id,{"series_id":series,"occurrence_key":anchor.isoformat()})
    return series


def expand_series(conn,horizon,now,only_series=None):
    """Materialize sequential occurrences exactly once, with bounded work.

    The next_index is advanced in the same transaction as inserts, so deleted
    or manually moved occurrences are not recreated. Never edit earlier rows.
    """
    args=(only_series,) if only_series else ()
    where="active=1 AND exhausted=0"+(" AND id=?" if only_series else "")
    series_rows=conn.execute(f"SELECT * FROM work_task_series WHERE {where} ORDER BY created_at,id",args).fetchall()
    total=0
    pending=False
    stamp=iso(now)
    for series in series_rows:
        index=series["next_index"]
        anchor=date.fromisoformat(series["anchor_date"])
        template=json.loads(series["template_json"])
        count=0
        while True:
            try:
                day=_occurrence_date(anchor,series["frequency"],index)
            except (ValueError,OverflowError):
                conn.execute("UPDATE work_task_series SET exhausted=1 WHERE id=?",(series["id"],))
                break
            if day.year>2200 or (series["until_date"] and day.isoformat()>series["until_date"]):
                conn.execute("UPDATE work_task_series SET exhausted=1 WHERE id=?",(series["id"],))
                break
            if day>horizon:
                break
            if total>=MAX_EXPANSION or count>=MAX_PER_SERIES:
                pending=True
                break
            delta=day-anchor
            start=iso(datetime.fromisoformat(series["anchor_start"])+delta) if series["anchor_start"] else None
            due=iso(datetime.fromisoformat(series["anchor_due"])+delta) if series["anchor_due"] else None
            all_day=day.isoformat() if series["anchor_all_day"] else None
            params={"agent":ATTENDANT,"title":template["title"],"note":template["note"],
                    "due_at":due,"priority":template["priority"],"status":"open","created_at":stamp,
                    "updated_at":stamp,"assigned_by":template["assigned_by"],"assigned_at":template["assigned_at"],
                    "all_day_date":all_day,"start_at":start,"duration_minutes":template["duration_minutes"],
                    "category":template["category"],"calendar_group":template.get("calendar_group","personal"),
                    "reminder_minutes_json":template["reminder_minutes_json"],
                    "checklist_json":template["checklist_json"],"document_ids_json":template["document_ids_json"],
                    "links_json":template["links_json"],"repeat":series["frequency"],"repeat_until":series["until_date"],
                    "series_id":series["id"],"occurrence_key":day.isoformat()}
            cols=list(params)
            cursor=conn.execute("INSERT OR IGNORE INTO work_tasks("+",".join(cols)+") VALUES("+
                                ",".join("?" for _ in cols)+")",[params[k] for k in cols])
            if cursor.rowcount:
                rebuild_reminders(conn,cursor.lastrowid,params)
                record_event(conn,"recurrence_created",None,
                             conn.execute("SELECT * FROM work_tasks WHERE id=?",(cursor.lastrowid,)).fetchone(),stamp)
            index+=1
            total+=1
            count+=1
        conn.execute("UPDATE work_task_series SET next_index=? WHERE id=?",(index,series["id"]))
    return {"generated":total,"pending":pending}


def stop_series(conn,row,now):
    row=dict(row)
    if not row.get("series_id"):
        raise ValueError("У задачи нет серии повторений")
    series=row["series_id"]
    # Preserve all earlier history, completed records and any occurrence
    # changed independently by the owner. Cancel only untouched future opens.
    conn.execute("UPDATE work_task_series SET active=0 WHERE id=?",(series,))
    today=now.astimezone(LOCAL).date().isoformat()
    where="""agent=? AND series_id=? AND status='open' AND occurrence_modified=0
             AND occurrence_key>? AND id<>?"""
    args=(ATTENDANT,series,today,row["id"])
    previous=conn.execute(f"SELECT * FROM work_tasks WHERE {where}",args).fetchall()
    stamp=iso(now)
    cursor=conn.execute(f"UPDATE work_tasks SET status='cancelled',updated_at=? WHERE {where}",
                        (stamp,*args))
    for before in previous:
        after=conn.execute("SELECT * FROM work_tasks WHERE id=?",(before["id"],)).fetchone()
        record_event(conn,"recurrence_stopped",before,after,stamp)
    return {"series_id":series,"series_active":False,"cancelled_count":cursor.rowcount}


def pending_reminders(conn,now):
    args=(ATTENDANT,iso(now))
    where="t.agent=? AND t.status IN ('open','in_progress') AND r.acknowledged_at IS NULL AND r.trigger_at<=?"
    count=conn.execute(f"""SELECT COUNT(*) FROM work_task_reminders r JOIN work_tasks t ON t.id=r.task_id
                         WHERE {where}""",args).fetchone()[0]
    rows=conn.execute(f"""SELECT r.id,r.task_id,t.title,r.trigger_at AS scheduled_at,r.reminder_minutes
                    FROM work_task_reminders r JOIN work_tasks t ON t.id=r.task_id WHERE {where}
                    ORDER BY r.trigger_at,r.id LIMIT ?""",args+(NOTIFICATION_LIMIT,)).fetchall()
    return [dict(r) for r in rows],count


def ack_reminder(conn,notification_id,now):
    if not isinstance(notification_id,str) or len(notification_id)>64:
        raise ValueError("Неверный идентификатор напоминания")
    row=conn.execute("""SELECT r.*,t.status FROM work_task_reminders r JOIN work_tasks t ON t.id=r.task_id
                    WHERE r.id=? AND t.agent=?""",(notification_id,ATTENDANT)).fetchone()
    if row is None:
        raise ValueError("Напоминание больше недоступно")
    if row["acknowledged_at"]:
        return {"acknowledged":notification_id}
    if row["trigger_at"]>iso(now) or row["status"] not in ("open","in_progress"):
        raise ValueError("Напоминание пока не активно")
    conn.execute("UPDATE work_task_reminders SET acknowledged_at=? WHERE id=?",(iso(now),notification_id))
    return {"acknowledged":notification_id}


def assignment_key(value):
    if value is None:
        return None
    try:
        if not isinstance(value,str) or str(uuid.UUID(value))!=value:
            raise ValueError()
    except (ValueError,AttributeError,TypeError):
        raise ValueError("Неверный идентификатор поручения") from None
    return value


def assignment_hash(values):
    # Legacy assignment requests had no calendar_group; default personal is
    # semantically identical and must retain the original retry fingerprint.
    values=dict(values)
    metadata=values.get("metadata")
    if isinstance(metadata,dict) and metadata.get("calendar_group")=="personal":
        metadata=dict(metadata)
        metadata.pop("calendar_group")
        values["metadata"]=metadata
    return hashlib.sha256(encode(values).encode("utf-8")).hexdigest()
