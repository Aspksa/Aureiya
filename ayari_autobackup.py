"""Daily local-only backup scheduler; never uploads, rotates or restores data."""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import json
import re
import shutil
import sqlite3
import threading
from ayari_backup import backup, BACKUP_NOTE

LOCAL = timezone(timedelta(hours=10))
CHECK_SECONDS = 300
RETRY = timedelta(hours=1)
MAX_DAILY_ATTEMPTS = 3
MIN_FREE_RESERVE = 64 * 1024**2
# Bound automatic work and disk use. Explicit manual backup remains available.
MAX_AUTO_BYTES = 2 * 1024**3
USER_TABLES = (
    "aureiya_model_settings", "aureiya_requests", "aureiya_chat",
    "aureiya_memory_records", "aureiya_memory_lessons", "work_documents",
    "work_tasks", "work_task_trash", "work_task_series", "work_task_reminders", "work_task_assignment_keys",
    "work_findings", "aureiya_time_corrections", "aureiya_time_capture", "aureiya_reports", "aureiya_memory_shares",
    "aureiya_personal_weekly", "aureiya_personal_overrides", "aureiya_personal_leaves", "work_task_events",
)
_TABLE = "aureiya_daily_backup"
_ERROR = "Автоматическая копия не создана. Проверьте доступ к локальной базе; доступен ручной запуск."
_LOW_DISK = "Недостаточно свободного места для безопасной автоматической копии. Старые копии не удалялись."
_TOO_LARGE = "База превышает предел автоматического копирования (2 ГиБ). Доступна ручная копия."


class AutoBackup:
    def __init__(self, path, *, enabled=False, clock=None, snapshot=None, disk_usage=None):
        self.path = Path(path).resolve()
        self.enabled = bool(enabled)
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self.snapshot = snapshot or backup
        self.disk_usage = disk_usage or shutil.disk_usage
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.tick_lock = threading.Lock()
        self.thread = None
        self.checkpoint = {}
        self.phase = "waiting" if enabled else "disabled"
        self.error = ""
        self.pending_checkpoint = False
        if self.enabled:
            try:
                self.checkpoint = self._load()
            except (OSError, sqlite3.Error, ValueError, TypeError, OverflowError):
                self.phase = "error"
                self.error = _ERROR

    def _connect(self):
        return sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=1)

    def _load(self):
        with closing(self._connect()) as db:
            db.execute(f"CREATE TABLE IF NOT EXISTS {_TABLE}(id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)")
            db.commit()
            row = db.execute(f"SELECT payload FROM {_TABLE} WHERE id=1").fetchone()
            result = json.loads(row[0]) if row else {}
            if not isinstance(result, dict):
                raise ValueError("Invalid checkpoint")
            # Whitelist persisted metadata: do not relay arbitrary SQLite text
            # or filesystem paths through the status endpoint.
            clean = {}
            for key in ("successful_day", "attempt_day"):
                value = result.get(key)
                if value:
                    clean[key] = date.fromisoformat(value).isoformat()
            if "attempts" in result:
                count = result["attempts"]
                if type(count) is not int or not 1 <= count <= MAX_DAILY_ATTEMPTS:
                    raise ValueError("Invalid checkpoint")
                clean["attempts"] = count
            if result.get("attempted_at"):
                attempted = datetime.fromisoformat(result["attempted_at"])
                if attempted.tzinfo is None:
                    raise ValueError("Invalid checkpoint")
                clean["attempted_at"] = attempted.astimezone(LOCAL).isoformat(timespec="seconds")
            if result.get("error"):
                clean["error"] = result["error"] if result["error"] in (_ERROR, _LOW_DISK, _TOO_LARGE) else _ERROR
            last = result.get("last_success")
            if last:
                if not isinstance(last, dict):
                    raise ValueError("Invalid checkpoint")
                name = last.get("name")
                if not isinstance(name, str) or not re.fullmatch(r"aureiya-\d{8}T\d{6}\.\d{6}Z-[a-f0-9]{32}\.sqlite3", name):
                    raise ValueError("Invalid checkpoint")
                size = last.get("size_bytes")
                stamp = datetime.fromisoformat(last.get("created_at", ""))
                if type(size) is not int or size < 1 or stamp.tzinfo is None or last.get("integrity") != "ok":
                    raise ValueError("Invalid checkpoint")
                clean["last_success"] = {"name": name, "relative_path": "backups/" + name,
                                         "size_bytes": size, "created_at": stamp.astimezone(timezone.utc).isoformat(timespec="seconds"),
                                         "integrity": "ok"}
            return clean

    def _persist(self, data):
        # Only sanitized scheduling metadata; never private rows or credentials.
        with closing(self._connect()) as db:
            db.execute(f"INSERT INTO {_TABLE}(id,payload) VALUES(1,?) "
                       "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                       (json.dumps(data, ensure_ascii=False),))
            db.commit()
        with self.lock:
            self.checkpoint = data

    def _meaningful(self):
        with closing(self._connect()) as db:
            names = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            return any(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone()
                       for table in USER_TABLES if table in names)

    def _now(self):
        return self.clock().astimezone(LOCAL)

    def _next(self, now, data):
        day = now.date().isoformat()
        successful = data.get("successful_day", "")
        if successful >= day or (data.get("attempt_day") == day and
                                data.get("attempts", 0) >= MAX_DAILY_ATTEMPTS):
            next_day = max(now.date(), date.fromisoformat(successful)) if successful else now.date()
            return datetime.combine(next_day + timedelta(days=1), datetime.min.time(), LOCAL)
        if data.get("attempt_day") == day and data.get("attempted_at"):
            return max(now, datetime.fromisoformat(data["attempted_at"]) + RETRY)
        return now

    def _preflight(self):
        size = self.path.stat().st_size
        wal = self.path.with_name(self.path.name + "-wal")
        if wal.exists():
            size += wal.stat().st_size
        if size > MAX_AUTO_BYTES:
            return _TOO_LARGE
        if self.disk_usage(self.path.parent).free < size * 2 + MIN_FREE_RESERVE:
            return _LOW_DISK
        return ""

    def _set_phase(self, phase, error=""):
        with self.lock:
            self.phase, self.error = phase, error

    def _failure(self, record, error):
        record = dict(record, error=error)
        try:
            self._persist(record)
        except (OSError, sqlite3.Error):
            # Keep backoff even if there is no space to update SQLite.
            with self.lock:
                self.checkpoint = record
        self._set_phase("error", error)

    def tick(self):
        """One deterministic scheduling pass. The real server calls from a worker."""
        if not self.enabled or self.stop_event.is_set() or not self.tick_lock.acquire(False):
            return False
        try:
            now = self._now()
            day = now.date().isoformat()
            with self.lock:
                record = dict(self.checkpoint)
            # Backoff before touching SQLite again after a disk/lock error.
            # A completed file whose checkpoint failed is retried as metadata
            # only, never by creating another snapshot.
            attempted = False
            try:
                if self.pending_checkpoint:
                    try:
                        self._persist(record)
                    except (OSError, sqlite3.Error):
                        return False
                    self.pending_checkpoint = False
                if self._next(now, record) > now:
                    if record.get("successful_day", "") >= day:
                        self._set_phase("complete")
                    else:
                        self._set_phase("error", record.get("error") or _ERROR)
                    return False
                disk = self._load()
                if disk.get("successful_day", "") > record.get("successful_day", ""):
                    record = disk
                    with self.lock:
                        self.checkpoint = disk
                if self._next(now, record) > now:
                    if record.get("successful_day", "") >= day:
                        self._set_phase("complete")
                    else:
                        self._set_phase("error", record.get("error") or _ERROR)
                    return False
                if not self._meaningful():
                    self._set_phase("waiting")
                    return False
                record = dict(record, attempt_day=day,
                              attempts=(record.get("attempts", 0) + 1 if record.get("attempt_day") == day else 1),
                              attempted_at=now.isoformat(timespec="seconds"), error="")
                attempted = True
                self._persist(record)
                self._set_phase("running")
                problem = self._preflight()
                if problem:
                    self._failure(record, problem)
                    return False
                if self.stop_event.is_set():
                    return False
                result = self.snapshot(self.path, cancelled=self.stop_event.is_set)
                if result.get("integrity") != "ok":
                    raise ValueError("Unverified snapshot")
                completed = self._now()
                # Whichever local date the snapshot completes on is covered.
                info = {k:result[k] for k in ("name", "relative_path", "size_bytes", "created_at", "integrity")}
                updated = dict(record, successful_day=max(day, completed.date().isoformat()),
                               last_success=info, error="")
                try:
                    self._persist(updated)
                except (OSError, sqlite3.Error):
                    # The verified file exists. Avoid creating another in this
                    # process; report the checkpoint failure, not lost data.
                    with self.lock:
                        self.checkpoint = updated
                    self.pending_checkpoint = True
                    self._set_phase("error", "Копия создана, но контрольная точка не сохранена. Проверьте локальную базу.")
                    return True
                self._set_phase("complete")
                return True
            except (OSError, sqlite3.Error, ValueError, TimeoutError, KeyError, TypeError, OverflowError):
                if not self.stop_event.is_set():
                    if not attempted:
                        record = dict(record, attempt_day=day,
                                      attempts=(record.get("attempts", 0) + 1 if record.get("attempt_day") == day else 1),
                                      attempted_at=now.isoformat(timespec="seconds"))
                    self._failure(record, _ERROR)
                return False
        finally:
            self.tick_lock.release()

    def status(self):
        with self.lock:
            data, phase, error = dict(self.checkpoint), self.phase, self.error
        now = self._now()
        return {"enabled": self.enabled, "status": phase,
                "timezone": "UTC+10", "today": now.date().isoformat(),
                "last_success": data.get("last_success"),
                "successful_day": data.get("successful_day"),
                "next_check_at": (max(now + timedelta(seconds=CHECK_SECONDS), self._next(now, data)).isoformat(timespec="seconds")
                                  if self.enabled else None),
                "error": error, "local_only": True, "includes_private_history": True,
                "note": BACKUP_NOTE + " Автоматически не чаще раза в сутки (UTC+10) при запущенной программе; пустая база пропускается. Старые копии не удаляются."}

    def start(self):
        if not self.enabled or self.thread is not None:
            return
        def loop():
            while not self.stop_event.is_set():
                self.tick()
                self.stop_event.wait(CHECK_SECONDS)
        self.thread = threading.Thread(target=loop, name="aureiya-local-backup", daemon=True)
        self.thread.start()

    def close(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join()
