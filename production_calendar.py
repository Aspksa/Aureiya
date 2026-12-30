"""Dated Russian federal five-day production calendar reference for 2027.

Local deterministic reference, not a live statutory update or a personal shift
schedule. Source: reproduced Government resolution 17.09.2026 No. 1187 and
five-day production calendar, checked 2026-12-30. Unknown years are deliberately
neutral; no holiday/working-day inference outside this verified year.
"""
from datetime import date, timedelta

REFERENCE_YEAR = 2027
SOURCE_URL = "https://www.consultant.ru/law/ref/calendar/proizvodstvennye/2027/"
RESOLUTION_URL = "https://www.consultant.ru/document/cons_doc_LAW_544706/"
CHECKED_DATE = "2026-12-30"
NOTE = ("Федеральный производственный календарь РФ на 2027 год: пятидневная "
        "40-часовая рабочая неделя. Справочные данные не определяют личные "
        "смены, региональные праздники или отпуска; обновления автоматически не загружаются.")

HOLIDAYS = {
    **{(1, day): "Новогодние каникулы" for day in (1, 2, 3, 4, 5, 6, 8)},
    (1, 7): "Рождество Христово",
    (2, 23): "День защитника Отечества",
    (3, 8): "Международный женский день",
    (5, 1): "Праздник Весны и Труда",
    (5, 9): "День Победы",
    (6, 12): "День России",
    (11, 4): "День народного единства",
}
# Resolution transfers and rest days following statutory holidays on weekends.
TRANSFERS = {
    (2, 22): ((2, 20), "Перенос выходного с 20 февраля"),
    (5, 3): ((5, 1), "Выходной за 1 мая"),
    (5, 10): ((5, 9), "Выходной за 9 мая"),
    (6, 14): ((6, 12), "Выходной за 12 июня"),
    (11, 5): ((1, 2), "Перенос выходного с 2 января"),
    (12, 31): ((1, 3), "Перенос выходного с 3 января"),
}
TRANSFER_ORIGINS = {origin: target for target, (origin, _) in TRANSFERS.items()}
SHORT_DAYS = {
    (2, 20): "Сокращённый рабочий день за 22 февраля",
    (4, 30): "Сокращённый день перед 1 мая",
    (6, 11): "Сокращённый день перед Днём России",
    (11, 3): "Сокращённый день перед Днём народного единства",
}
LABELS = {
    "work": "Рабочий день", "short": "Сокращённый рабочий день",
    "weekend": "Выходной день", "holiday": "Нерабочий праздничный день",
    "transfer": "Перенесённый выходной", "unknown": "Не проверено",
}


def _full_date(monthday):
    return date(REFERENCE_YEAR, *monthday).isoformat()


def day_info(day):
    """Classify a real date according to the verified 2027 reference."""
    if type(day) is not date:
        raise ValueError("Нужна календарная дата")
    if day.year != REFERENCE_YEAR:
        return {"status": "unknown", "label": LABELS["unknown"],
                "name": "", "verified": False, "working": None, "hours_40": None}
    md = (day.month, day.day)
    name = ""
    if md in SHORT_DAYS:  # Includes the working Saturday 20 February.
        status, name, hours = "short", SHORT_DAYS[md], 7
    elif md in HOLIDAYS:
        status, name, hours = "holiday", HOLIDAYS[md], 0
    elif md in TRANSFERS:
        status, name, hours = "transfer", TRANSFERS[md][1], 0
    elif day.weekday() >= 5:
        status, hours = "weekend", 0
    else:
        status, hours = "work", 8
    item = {"status": status, "label": LABELS[status], "name": name,
            "verified": True, "working": hours > 0, "hours_40": hours}
    if md in TRANSFERS:
        item["transfer_from"] = _full_date(TRANSFERS[md][0])
    if md in TRANSFER_ORIGINS:
        item["transfer_to"] = _full_date(TRANSFER_ORIGINS[md])
    return item


def period_summary(start, end):
    """Inclusive range, at most 366 dates; no totals from unverified years."""
    if type(start) is not date or type(end) is not date or not 0 <= (end-start).days < 366:
        raise ValueError("Период производственного календаря неверен")
    count = (end-start).days+1
    verified = start.year == end.year == REFERENCE_YEAR
    meta = {"year": start.year if start.year == end.year else None,
            "reference_year": REFERENCE_YEAR, "verified": verified,
            "source_url": SOURCE_URL, "resolution_url": RESOLUTION_URL,
            "checked_date": CHECKED_DATE, "calendar_days": count,
            "note": NOTE if verified else
                    "Производственные данные проверены только для 2027 года; "
                    "для непроверенного периода норма рабочих часов не вычисляется. " + NOTE,
            "working_days": None, "rest_days": None, "shortened_days": None,
            "hours_40": None}
    if verified:
        dates = [day_info(start+timedelta(days=n)) for n in range(count)]
        meta.update(working_days=sum(d["working"] for d in dates),
                    rest_days=sum(not d["working"] for d in dates),
                    shortened_days=sum(d["status"]=="short" for d in dates),
                    hours_40=sum(d["hours_40"] for d in dates))
    return meta
