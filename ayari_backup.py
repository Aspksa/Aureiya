"""Explicit, local-only SQLite backups for the owner's Ayari workspace.

The caller supplies the application's configured database path, never a request
path.  The backup contains the *whole* local database (all agents and private
history), not a calendar-only export.  No restore, retention or upload occurs.
"""
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import errno
import os
import sqlite3
import tempfile
import time
import uuid


BACKUP_TIMEOUT = 45.0
BACKUP_NOTE = (
    "Резервная копия всей локальной базы: включает личную историю, память, "
    "документы и поручения всех персонажей. API-ключ из памяти сервера не "
    "сохраняется в базе; личные записи могут содержать конфиденциальные данные. "
    "Храните файл в безопасном месте. Ничего не отправлено, не восстановлено и не удалено."
)


def _discard(path):
    """Remove only a file reserved by this operation; never scan old backups."""
    if path is not None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            # A failed cleanup may leave a clearly named partial file; do not
            # attempt broader deletion or replace any user's previous backup.
            pass


def _publish(partial, directory, stamp):
    """Publish a complete file without replacing an earlier backup.

    Hard-link publication is atomic and refuses an existing name. For volumes
    without hard-link support (e.g. removable disks), first reserve an empty
    name with O_EXCL and replace only that name with our verified partial file.
    All handles are closed before publication, including on Windows.
    """
    for _ in range(10):
        final = directory / f"aureiya-{stamp}-{uuid.uuid4().hex}.sqlite3"
        try:
            os.link(partial, final)
            return final
        except FileExistsError:
            continue
        except OSError as exc:
            # Windows may return EPERM for filesystems lacking hard links.
            if exc.errno not in (errno.EPERM, errno.EACCES, errno.EXDEV,
                                 errno.ENOSYS, errno.EMLINK, errno.EINVAL,
                                 getattr(errno, 'ENOTSUP', -1),
                                 getattr(errno, 'EOPNOTSUPP', -1)):
                raise
        try:
            fd = os.open(final, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            continue
        try:
            os.close(fd)
            os.replace(partial, final)
            return final
        except BaseException:
            _discard(final)
            raise
    raise FileExistsError("Could not reserve a unique backup name")


def backup(path, *, cancelled=None):
    """Return metadata for a newly created, integrity-checked SQLite snapshot.

    SQLite's online backup API reads a consistent committed snapshot, including
    data in the WAL. Opening the source with mode=ro never creates a missing
    database or updates its schema. Only the private sibling backups directory
    is used. Values are JSON serializable and contain no absolute path or rows.
    """
    partial = None
    try:
        source = Path(path).resolve(strict=True)
        if not source.is_file() or source.stat().st_size == 0:
            raise ValueError("Локальная база не найдена или пуста.")
        directory = source.parent / "backups"
        directory.mkdir(mode=0o700, exist_ok=True)
        if (directory.is_symlink() or not directory.is_dir() or
                directory.resolve(strict=True) != directory):
            raise ValueError("Папка резервных копий должна быть локальной папкой рядом с базой.")
        opened_at = datetime.now(timezone.utc)
        stamp = opened_at.strftime("%Y%m%dT%H%M%S.%fZ")
        fd, tmp_name = tempfile.mkstemp(prefix=f".aureiya-{stamp}-", suffix=".sqlite3.partial",
                                        dir=directory)
        partial = Path(tmp_name)
        os.close(fd)
        deadline = time.monotonic() + BACKUP_TIMEOUT

        def progress(status, remaining, total):
            if (cancelled is not None and cancelled()) or time.monotonic() > deadline:
                raise TimeoutError("SQLite backup deadline exceeded")

        with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=5)) as src:
            with closing(sqlite3.connect(str(partial), timeout=5)) as dst:
                src.backup(dst, pages=128, progress=progress, sleep=0.05)
                dst.commit()
                # integrity_check may itself be large; bound that work too.
                dst.set_progress_handler(lambda: int((cancelled is not None and cancelled()) or time.monotonic() > deadline), 10000)
                # Publish a standalone main DB file, never rely on temporary
                # -wal/-shm sidecars even when the source runs in WAL mode.
                if dst.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                    raise sqlite3.DatabaseError("Could not finalize standalone backup")
                result = dst.execute("PRAGMA integrity_check").fetchall()
                if result != [("ok",)]:
                    raise sqlite3.DatabaseError("Backup did not pass integrity_check")
        if cancelled is not None and cancelled():
            raise TimeoutError("Backup cancelled")
        # Complete and close all SQLite handles before renaming/linking the file.
        with partial.open("r+b") as f:
            os.fsync(f.fileno())
        size = partial.stat().st_size
        if size <= 0:
            raise sqlite3.DatabaseError("Empty backup")
        final = _publish(partial, directory, stamp)
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        return {
            "name": final.name,
            "relative_path": "backups/" + final.name,
            "created_at": created_at,
            "size_bytes": size,
            "integrity": "ok",
            "local_only": True,
            "includes_private_history": True,
            "note": BACKUP_NOTE,
        }
    except (OSError, sqlite3.Error, TimeoutError) as exc:
        # Never put raw SQLite errors, database contents, or absolute paths in
        # an HTTP error. No incomplete snapshot is returned as a success.
        raise ValueError("Не удалось создать резервную копию. Проверьте доступ к локальной базе и свободное место; можно повторить вручную.") from None
    finally:
        if partial is not None:
            _discard(partial)
            # SQLite normally removes these on close. If an exception happened
            # midway, clean only sidecars for our own unique temporary filename.
            for ext in ("-journal", "-wal", "-shm"):
                _discard(Path(str(partial) + ext))
