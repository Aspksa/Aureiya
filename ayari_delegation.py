"""Explicit, local supervisor-composer commands for Ayari's task planner.

This only prepares editable fields. It never writes a task, reads private
calendar data, calls a model, or executes quoted/hypothetical content.
"""
from __future__ import annotations

import re
import uuid
from ayari_planning import parse_date

SUPERVISORS = frozenset({"empress", "elder", "younger"})

# Only an anchored imperative addressed to Ayari qualifies. A normal mention,
# quotation, question, conditional, model report or code block is not a command.
_PREFIX = re.compile(
    r"^(?:поручи\s+аяри(?:\s*[,：:—–-]\s*|\s+)|"
    r"аяри\s*[,：:]\s*(?:(?:добавь|запиши)(?:\s+(?:дело|задачу|поручение))?|"
    r"запланируй|напомни(?:\s+мне)?|поставь\s+(?:задачу|поручение))"
    r"(?:\s*[:—–-]\s*|\s+)|"
    r"аяри\s*[,：:]\s*(?=(?:подготовь|проверь|составь|организуй|сделай|"
    r"заполни|напиши|позвони|отправь|купи|забронируй|не забудь)\b))", re.IGNORECASE,
)
_HYPOTHETICAL = re.compile(
    r"^(?:если|например|допустим|представь|что|как|можно\s+ли|может\s+ли|"
    r"какое|какую|почему|зачем|когда\s+лучше)\b", re.IGNORECASE,
)
_WEEKDAYS = r"(?:понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье)"
_MONTHS = r"(?:января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)"
_DATE = (
    r"(?:послезавтра|завтра|сегодня|(?:в(?:о)?\s+)?" + _WEEKDAYS
    + r"|\d{4}-\d{2}-\d{2}[Tt]\d{2}:\d{2}(?::00)?(?:[Zz]|[+-]\d{2}:\d{2})|\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}\s+"
    + _MONTHS + r"(?:\s+\d{4}(?:\s+года)?)?)"
)
_CLOCK = r"(?:\s+(?:в\s+)?\d{1,2}:\d{2}|\s+в\s+\d{1,2}(?:\s+час(?:а|ов)?(?:\s+\d{1,2}\s+минут(?:а|ы)?)?)?|\s+\d{1,2}\s+час(?:а|ов)?)?"
# Date may lead the command body or be its trailing scheduling expression.
# Only remove it from title if date parsing succeeds. Words such as «за» do
# not indicate a deadline, and unparsed phrases remain visible in the note.
_LEADING_DATE = re.compile(
    r"^(?:на\s+|до\s+|к\s+)?(?P<when>" + _DATE + _CLOCK
    + r")(?=\s+|[,;:])\s*[,;:]?\s*(?P<task>.+)$", re.IGNORECASE | re.DOTALL,
)
_TRAILING_DATE = re.compile(
    r"^(?P<task>.+?)\s+(?:на\s+|до\s+|к\s+)?(?P<when>" + _DATE + _CLOCK
    + r")\s*[.!]?$", re.IGNORECASE | re.DOTALL,
)
_AMBIGUOUS_DATE = re.compile(
    r"\b(?:послезавтра|завтра|сегодня|через|вечером|утром|днём|днем|"
    r"на\s+неделе|на\s+следующей|к\s+вечеру|в\s+\d{1,2}(?::\d{2})?)\b"
    r"|\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}(?:\.\d{2,4})?"
    r"|\b" + _WEEKDAYS + r"\b|\b" + _MONTHS + r"\b|\b\d{1,2}:\d{2}\b",
    re.IGNORECASE,
)
_NON_DEADLINE = re.compile(r"\b(?:за|от|по)\s*$", re.IGNORECASE)


def command_body(text):
    """Return task body or None without any side effect."""
    if not isinstance(text, str):
        return None
    text = text.strip()
    match = _PREFIX.match(text)
    if not match:
        return None
    body = text[match.end():].strip()
    if not body or body.endswith(("?", "？")) or _HYPOTHETICAL.match(body):
        return None
    # More than one line can be a detailed task, but never treat code blocks
    # or explicit pasted transcripts as executable instructions.
    if body.startswith(("```", ">", "assistant:", "user:")):
        return None
    return body


def parse_delegation(agent, text, offset_minutes=600, now=None):
    if not isinstance(agent,str) or agent not in SUPERVISORS:
        raise ValueError("Поручение Аяри можно оформить из беседы Аурэйи, Сэйры или Мию.")
    if not isinstance(text,str) or len(text)>12000 or "\x00" in text:
        raise ValueError("Некорректный текст поручения.")
    if type(offset_minutes) is not int or not -720 <= offset_minutes <= 840:
        raise ValueError("Некорректный часовой пояс.")
    body=command_body(text)
    if body is None:
        return {"matched":False}
    if len(body)>2000:
        raise ValueError("Текст поручения длиннее 2 000 символов. Сократи его, чтобы сохранить всё описание.")
    try:
        body.encode("utf-8")
    except UnicodeError:
        raise ValueError("Текст поручения содержит недопустимые символы.") from None
    task=body.strip()
    warning=""
    date=time_text=due_at=None
    # A single clear schedule expression is enough. Never select one of
    # multiple conflicting dates/times silently.
    match = _LEADING_DATE.match(task)
    if not match:
        match = _TRAILING_DATE.match(task)
        if match and _NON_DEADLINE.search(match.group("task")):
            match=None
    if match:
        candidate=match.group("task").strip(" ,;:")
        phrase=match.group("when").strip()
        if _AMBIGUOUS_DATE.search(candidate):
            warning="В поручении несколько возможных дат или сроков. Выбери дату и время самостоятельно."
        else:
            try:
                parsed=parse_date(phrase,offset_minutes=offset_minutes,now=now)
            except ValueError:
                warning="Не удалось однозначно определить срок. Выбери дату и время самостоятельно."
            else:
                task=candidate
                date,time_text,due_at=parsed["date"],parsed["time"],parsed["due_at"]
                if time_text is None:
                    warning="Указана только дата: поручение будет на весь день; точное время не назначено."
    elif _AMBIGUOUS_DATE.search(task):
        warning="Возможный срок не распознан однозначно. Укажи его вручную или оставь поручение без срока."
    title = " ".join(task.split())
    if not title:
        raise ValueError("Добавь описание самого поручения.")
    note = body  # complete original user instruction; never substitute a model paraphrase
    if len(title)>200:
        title=title[:199].rstrip()+"…"
    return {
        "matched":True,"title":title,"note":note,"date":date,"time":time_text,
        "due_at":due_at,"all_day_date":date if date and not time_text else None,
        "priority":"normal","warning":warning,"offset_minutes":offset_minutes,
        "assignment_key":str(uuid.uuid4()),
    }


def delegation_preview(agent, data):
    if not isinstance(data,dict) or set(data)-{"text","offset_minutes"}:
        raise ValueError("Неверные параметры предпросмотра поручения.")
    return parse_delegation(agent,data.get("text"),data.get("offset_minutes",600))
