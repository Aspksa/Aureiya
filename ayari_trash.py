"""Private, explicitly reversible trash for the owner's Аяри tasks.

A trash entry is a snapshot of the exact task row and its reminder records.
Moving, restoring or purging is a caller-owned SQLite transaction. Live task
queries do not see trashed rows. Assignment keys and recurrence cursors remain
reserved even after permanent purge, preventing unintended recreation.
"""
from __future__ import annotations

import json
import re
import sqlite3

import ayari_tasks as tasks

ATTENDANT = tasks.ATTENDANT
VERSION = 1
_BASE_COLUMNS = frozenset(("id","agent","title","note","due_at","priority","status",
                           "created_at","updated_at","completed_at","assigned_by","assigned_at"))
_REMINDER_COLUMNS = frozenset(("id","task_id","trigger_at","reminder_minutes","acknowledged_at"))
_ACTIVE = ("open","in_progress")
_STATUSES = (*_ACTIVE,"done","cancelled")
PURGE_NOTE = (
    "Задача удалена из корзины текущей базы. Существующие резервные копии "
    "не изменены. Другие экземпляры и шаблон повторения не изменены. Это не гарантирует физическое стирание всех следов с диска."
)
STOPPED_NOTE = (
    "Серия остановлена или недоступна: задача будет восстановлена как отменённая. "
    "Повторения не возобновляются."
)


def migrate(conn):
    """Add the private archive, without modifying existing task rows."""
    conn.execute("""CREATE TABLE IF NOT EXISTS work_task_trash(
        task_id INTEGER PRIMARY KEY,
        deleted_at TEXT NOT NULL,
        row_json TEXT NOT NULL,
        reminders_json TEXT NOT NULL,
        snapshot_version INTEGER NOT NULL DEFAULT 1)""")
    conn.execute("""CREATE INDEX IF NOT EXISTS work_task_trash_order
        ON work_task_trash(deleted_at DESC,task_id DESC)""")


def move_to_trash(conn,row,stamp):
    """Archive then remove the live task/reminders in the same transaction."""
    item=dict(row)
    if item.get("agent")!=ATTENDANT or type(item.get("id")) is not int:
        raise ValueError("В корзину можно перенести только задачу Аяри")
    task_id=item["id"]
    reminders=[dict(r) for r in conn.execute(
        "SELECT * FROM work_task_reminders WHERE task_id=? ORDER BY id",(task_id,))]
    if conn.execute("SELECT 1 FROM work_task_trash WHERE task_id=?",(task_id,)).fetchone():
        # No overwrite of an earlier snapshot if database inconsistency exists.
        raise ValueError("Задача уже находится в корзине")
    conn.execute("""INSERT INTO work_task_trash(task_id,deleted_at,row_json,reminders_json,snapshot_version)
        VALUES(?,?,?,?,?)""",(task_id,stamp,tasks.encode(item),tasks.encode(reminders),VERSION))
    conn.execute("DELETE FROM work_task_reminders WHERE task_id=?",(task_id,))
    deleted=conn.execute("DELETE FROM work_tasks WHERE id=? AND agent=?",(task_id,ATTENDANT))
    if deleted.rowcount!=1:
        raise ValueError("Задача больше недоступна")
    tasks.record_event(conn,"deleted",item,None,stamp)
    # Keep assignment-key tombstones and the series cursor, unchanged.
    return {"deleted":task_id,"trashed":True}


def _entry(conn,item):
    row=conn.execute("SELECT * FROM work_task_trash WHERE task_id=?",(item,)).fetchone()
    if row is None:
        raise ValueError("Задача не найдена в корзине")
    return row


def _snapshot(entry):
    """Decode only a known-version private snapshot; fail closed if damaged."""
    if entry["snapshot_version"]!=VERSION:
        raise ValueError("Версия записи корзины не поддерживается")
    try:
        row=json.loads(entry["row_json"])
        reminders=json.loads(entry["reminders_json"])
    except (ValueError,TypeError):
        raise ValueError("Запись корзины повреждена") from None
    if (not isinstance(row,dict) or not _BASE_COLUMNS.issubset(row)
            or not (set(tasks.META_COLUMNS)-set(tasks.EVIDENCE_DEFAULTS)).issubset(row)
            or row["agent"]!=ATTENDANT or type(row["id"]) is not int or row["id"]!=entry["task_id"]
            or row["status"] not in _STATUSES or any(v is not None and type(v) not in (str,int,float) for v in row.values())
            or not isinstance(row["title"],str)
            or not isinstance(row["note"],str) or not isinstance(reminders,list)):
        raise ValueError("Запись корзины повреждена")
    # Old 1.0 snapshots predate calendar groups and completion evidence.
    # Restore them with explicit legacy defaults, not reconstructed history.
    for field,default in tasks.EVIDENCE_DEFAULTS.items():
        row.setdefault(field,default)
    ids=set()
    for r in reminders:
        if (not isinstance(r,dict) or set(r)!=_REMINDER_COLUMNS or r["task_id"]!=row["id"]
                or not isinstance(r["id"],str) or not r["id"] or len(r["id"])>64
                or r["id"] in ids or not isinstance(r["trigger_at"],str)
                or type(r["reminder_minutes"]) is not int or not 0<=r["reminder_minutes"]<=10080
                or (r["acknowledged_at"] is not None and not isinstance(r["acknowledged_at"],str))):
            raise ValueError("Запись напоминаний в корзине повреждена")
        ids.add(r["id"])
    return row,reminders


def _state(conn,row,reminders):
    """Return whether exact identity can be restored and any cancellation."""
    columns={r["name"] for r in conn.execute("PRAGMA table_info(work_tasks)")}
    if any(n not in columns or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",n) for n in row):
        return False,"Схема записи корзины отличается от текущей базы",False
    if conn.execute("SELECT 1 FROM work_tasks WHERE id=?",(row["id"],)).fetchone():
        return False,"Исходный идентификатор уже занят; восстановление не выполнено",False
    series_id=row.get("series_id")
    occurrence=row.get("occurrence_key")
    if series_id and occurrence is not None and conn.execute(
            "SELECT 1 FROM work_tasks WHERE series_id=? AND occurrence_key=?",(series_id,occurrence)).fetchone():
        return False,"Этот экземпляр повторения уже существует; восстановление не выполнено",False
    if conn.execute("SELECT 1 FROM work_task_reminders WHERE task_id=?",(row["id"],)).fetchone():
        return False,"Найден конфликт напоминаний; восстановление не выполнено",False
    for reminder in reminders:
        if conn.execute("SELECT 1 FROM work_task_reminders WHERE id=?",(reminder["id"],)).fetchone():
            return False,"Найден конфликт напоминаний; восстановление не выполнено",False
    if series_id:
        series=conn.execute("SELECT active FROM work_task_series WHERE id=?",(series_id,)).fetchone()
        if (series is None or not series["active"]) and row["status"] in _ACTIVE:
            return True,STOPPED_NOTE,True
    return True,"",False


def list_trash(conn,now,limit,offset):
    if type(limit) is not int or not 1<=limit<=100 or type(offset) is not int or not 0<=offset<=1000000:
        raise ValueError("Неверная страница корзины")
    total=conn.execute("SELECT COUNT(*) FROM work_task_trash").fetchone()[0]
    entries=conn.execute("""SELECT * FROM work_task_trash ORDER BY deleted_at DESC,task_id DESC
        LIMIT ? OFFSET ?""",(limit,offset)).fetchall()
    result=[]
    for entry in entries:
        try:
            row,reminders=_snapshot(entry)
            available,note,_=_state(conn,row,reminders)
            info=tasks.result_row(row,now,conn)
        except (ValueError,TypeError,KeyError):
            # Corrupt snapshots remain visible for diagnosis, never fabricated
            # as a valid task or silently discarded.
            info={"id":entry["task_id"],"title":"Повреждённая запись корзины"}
            available=False
            note="Запись не может быть восстановлена"
        result.append(dict(info,deleted_at=entry["deleted_at"],
                           restore_available=available,restore_note=note))
    return {"tasks":result,"total":total,"limit":limit,"offset":offset}


def restore(conn,item,now):
    entry=_entry(conn,item)
    row,reminders=_snapshot(entry)
    available,note,cancelled=_state(conn,row,reminders)
    if not available:
        raise ValueError(note)
    if cancelled:
        # Keep a stopped series stopped, even if an open occurrence was in the
        # trash when the explicit stop occurred. No reopening/re-generation.
        row["status"]="cancelled"
        row["completed_at"]=None
        row["updated_at"]=tasks.iso(now)
        for field in tasks.COMPLETION_FIELDS:
            row[field]=tasks.EVIDENCE_DEFAULTS[field]
    # Use only SQLite schema column names, never request-provided identifiers.
    # An unexpected column is an unsupported snapshot/schema and blocks
    # restoration rather than silently dropping a field from it.
    columns={r["name"] for r in conn.execute("PRAGMA table_info(work_tasks)")}
    names=list(row)
    if any(n not in columns or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",n) for n in names):
        raise ValueError("Схема записи корзины отличается от текущей базы")
    try:
        conn.execute("INSERT INTO work_tasks("+",".join(names)+") VALUES("+
                     ",".join("?" for _ in names)+")",[row[n] for n in names])
        for r in reminders:
            conn.execute("""INSERT INTO work_task_reminders
                 (id,task_id,trigger_at,reminder_minutes,acknowledged_at) VALUES(?,?,?,?,?)""",
                 (r["id"],r["task_id"],r["trigger_at"],r["reminder_minutes"],r["acknowledged_at"]))
        removed=conn.execute("DELETE FROM work_task_trash WHERE task_id=?",(item,))
        if removed.rowcount!=1:
            raise ValueError("Запись корзины больше недоступна")
    except sqlite3.IntegrityError:
        # Caller transaction rolls back every restored row on conflict.
        raise ValueError("Конфликт данных при восстановлении; запись сохранена в корзине") from None
    restored=conn.execute("SELECT * FROM work_tasks WHERE id=? AND agent=?",(item,ATTENDANT)).fetchone()
    if restored is None:
        raise ValueError("Задача не восстановлена")
    tasks.record_event(conn,"restored",None,restored,tasks.iso(now))
    return dict(tasks.result_row(restored,now,conn),restored=True,restore_note=note)


def purge(conn,item,confirmed):
    if confirmed is not True:
        raise ValueError("Окончательное удаление требует явного подтверждения")
    _entry(conn,item)
    conn.execute("DELETE FROM work_task_trash WHERE task_id=?",(item,))
    # Honor permanent deletion of task-specific evidence as well. Identity
    # tombstones remain, and previous backups are not altered.
    conn.execute("DELETE FROM work_task_events WHERE task_id=?",(item,))
    # Preserve identity tombstones; no automatic removal of backup copies.
    return {"purged":item,"note":PURGE_NOTE}
