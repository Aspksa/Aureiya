"""Owner-defined local schedule and capacity. No model or federal calendar inference."""
from contextlib import contextmanager, closing
from datetime import date, datetime, timedelta, timezone
import json
import re
import sqlite3

from ayari_tasks import expand_series, LOCAL, iso

ATTENDANT = "attendant"
ACTIONS = frozenset(("schedule_get", "schedule_weekly", "schedule_override",
                     "schedule_leave_add", "schedule_leave_remove", "schedule_year",
                     "schedule_upcoming"))
KINDS = ("vacation", "sick", "off")
LIMIT = 10000
NOTE = ("Личный график UTC+10, только явно заданные часы. Отсутствие графика не означает выходной. "
        "Отпуск, больничный и выходной перекрывают рабочие интервалы. "
        "Это план, а не табель отработанного времени; государственные праздники не меняют личный график.")


def _clock():
    return datetime.now(timezone.utc)


def _day(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("Укажите дату в формате ГГГГ-ММ-ДД")
    try:
        d = date.fromisoformat(value)
        if not 1900 <= d.year <= 2200:
            raise ValueError()
        return d
    except ValueError:
        raise ValueError("Некорректная дата") from None


def _minute(value, end=False):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}",value):
        raise ValueError("Время должно быть в формате ЧЧ:ММ")
    hour, minute = map(int,value.split(":"))
    if end and hour == 24 and minute == 0:
        return 1440
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError("Некорректное время")
    return hour * 60 + minute


def _fmt(value):
    return f"{value//60:02}:{value%60:02}"


def _intervals(value):
    if not isinstance(value,list) or len(value) > 12:
        raise ValueError("До 12 рабочих интервалов на день")
    parts = []
    for part in value:
        if not isinstance(part,dict) or set(part) != {"start","end"}:
            raise ValueError("Нужны начало и конец каждого интервала")
        start, end = _minute(part["start"]), _minute(part["end"], True)
        if start >= end:
            raise ValueError("Интервал через полночь разделите на два дня: до 24:00 и с 00:00")
        parts.append((start,end))
    parts.sort()
    if any(parts[i-1][1] > parts[i][0] for i in range(1,len(parts))):
        raise ValueError("Рабочие интервалы не должны пересекаться")
    return [{"start":_fmt(a),"end":_fmt(b)} for a,b in parts]


def _pairs(parts):
    return [(_minute(i["start"]),_minute(i["end"],True)) for i in parts]


def _union(parts):
    merged = []
    for a,b in sorted(parts):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0],max(merged[-1][1],b))
        else:
            merged.append((a,b))
    return merged


def _size(parts):
    return sum(b-a for a,b in parts)


def _intersection(a,b):
    return sum(max(0,min(y,v)-max(x,u)) for x,y in a for u,v in b)


def _bounds(day):
    return datetime(day.year,day.month,day.day,tzinfo=LOCAL)


def _stamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("Missing timezone")
    return dt.astimezone(LOCAL)


class PersonalSchedule:
    def __init__(self,path,clock=None):
        self.path = str(path)
        self.clock = clock or _clock
        with self.db() as c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS aureiya_personal_weekly(
                  id INTEGER PRIMARY KEY CHECK(id=1), weekly_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS aureiya_personal_overrides(
                  day TEXT PRIMARY KEY, intervals_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS aureiya_personal_leaves(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, start_date TEXT NOT NULL,
                  end_date TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('vacation','sick','off')));
            """)

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path,timeout=8)) as c:
            c.row_factory = sqlite3.Row
            with c:
                yield c

    def _config(self,c,today,selected):
        row = c.execute("SELECT weekly_json FROM aureiya_personal_weekly WHERE id=1").fetchone()
        weekly = json.loads(row[0]) if row else None
        overrides = [{"date":r["day"],"intervals":json.loads(r["intervals_json"])}
                     for r in c.execute("SELECT * FROM aureiya_personal_overrides ORDER BY day")]
        leaves = [dict(r) for r in c.execute("SELECT * FROM aureiya_personal_leaves ORDER BY start_date,id")]
        day=self._capacity(selected,weekly,{r["date"]:r["intervals"] for r in overrides},leaves)
        return {"configured":weekly is not None,"weekly":weekly,"overrides":overrides,"leaves":leaves,
                "today":today.isoformat(),"timezone":"UTC+10","note":NOTE,
                "day":day,"selected_day":day}

    @staticmethod
    def _capacity(day,weekly,overrides,leaves):
        key = day.isoformat()
        leave = next((r for r in leaves if r["start_date"]<=key<=r["end_date"]),None)
        if leave:
            intervals,source = [],"leave"
        elif key in overrides:
            intervals,source = overrides[key],"override"
        elif weekly is not None:
            intervals,source = weekly[str(day.weekday())],"weekly"
        else:
            intervals,source = None,"unknown"
        return {"date":key,"intervals":intervals,"source":source,
                "capacity_minutes":None if intervals is None else _size(_pairs(intervals)),
                "leave_kind":leave["kind"] if leave else None,"configured":intervals is not None}

    def action(self,agent,action,data):
        if agent != ATTENDANT:
            raise ValueError("Личный график доступен только Аяри")
        allowed = {
            "schedule_get": {"date"},
            "schedule_weekly": {"weekly"},
            "schedule_override": {"date","intervals","next_intervals"},
            "schedule_leave_add":{"start_date","end_date","kind"},
            "schedule_leave_remove":{"id"},
            "schedule_year":{"year","calendar_group"},
            "schedule_upcoming":{"date","days","offset","limit","calendar_group"},
        }
        if action not in allowed or not isinstance(data,dict) or set(data)-allowed[action]-{"action"}:
            raise ValueError("Неверные параметры личного графика")
        group=data.get("calendar_group","all")
        if group not in ("all","personal","work","family"):
            raise ValueError("Неизвестная группа календаря")
        now = self.clock()
        today = now.astimezone(LOCAL).date()
        if action == "schedule_year":
            year = data.get("year",today.year)
            if type(year) is not int or not 1900<=year<=2200:
                raise ValueError("Неверный год")
            return self.year(year,now,group)
        if action == "schedule_upcoming":
            first = _day(data["date"]) if "date" in data else today
            days, offset, limit = data.get("days",7),data.get("offset",0),data.get("limit",50)
            if type(days) is not int or days not in (7,14,30):
                raise ValueError("Период: 7, 14 или 30 дней")
            if type(offset) is not int or not 0<=offset<=LIMIT or type(limit) is not int or not 1<=limit<=100:
                raise ValueError("Некорректный диапазон списка")
            return self.upcoming(first,days,offset,limit,now,group)
        selected = _day(data["date"]) if "date" in data else today
        with self.db() as c:
            c.execute("BEGIN" if action=="schedule_get" else "BEGIN IMMEDIATE")
            if action == "schedule_weekly":
                if "weekly" not in data:
                    raise ValueError("Укажите недельный график")
                weekly = data["weekly"]
                if weekly is None:
                    c.execute("DELETE FROM aureiya_personal_weekly WHERE id=1")
                else:
                    if not isinstance(weekly,dict) or set(weekly)!={str(i) for i in range(7)}:
                        raise ValueError("Укажите интервалы всех семи дней; пустой день означает выходной")
                    weekly={k:_intervals(v) for k,v in weekly.items()}
                    c.execute("INSERT INTO aureiya_personal_weekly VALUES(1,?) ON CONFLICT(id) DO UPDATE SET weekly_json=excluded.weekly_json",
                              (json.dumps(weekly),))
            elif action == "schedule_override":
                if "date" not in data or "intervals" not in data:
                    raise ValueError("Укажите дату и интервалы")
                changes=[(selected,data["intervals"])]
                if "next_intervals" in data:
                    if data["intervals"] is None or not isinstance(data["next_intervals"],list):
                        raise ValueError("Для двух последовательных дней укажите оба списка интервалов")
                    following=selected+timedelta(days=1)
                    if following.year>2200:
                        raise ValueError("Дата выхода за пределы графика")
                    changes.append((following,data["next_intervals"]))
                for change_day,intervals in changes:
                    key=change_day.isoformat()
                    if intervals is None:
                        c.execute("DELETE FROM aureiya_personal_overrides WHERE day=?",(key,))
                    else:
                        parts=_intervals(intervals)
                        exists=c.execute("SELECT 1 FROM aureiya_personal_overrides WHERE day=?",(key,)).fetchone()
                        if not exists and c.execute("SELECT COUNT(*) FROM aureiya_personal_overrides").fetchone()[0]>=2000:
                            raise ValueError("Достигнут предел индивидуальных дней (2000)")
                        c.execute("INSERT INTO aureiya_personal_overrides VALUES(?,?) ON CONFLICT(day) DO UPDATE SET intervals_json=excluded.intervals_json",
                                  (key,json.dumps(parts)))
            elif action == "schedule_leave_add":
                start,end=_day(data.get("start_date")),_day(data.get("end_date"))
                kind=data.get("kind")
                if kind not in KINDS or end<start:
                    raise ValueError("Укажите тип и корректный диапазон отсутствия")
                if c.execute("SELECT 1 FROM aureiya_personal_leaves WHERE start_date<=? AND end_date>=?",
                             (end.isoformat(),start.isoformat())).fetchone():
                    raise ValueError("Этот период пересекается с уже сохранённым отсутствием")
                if c.execute("SELECT COUNT(*) FROM aureiya_personal_leaves").fetchone()[0]>=2000:
                    raise ValueError("Достигнут предел периодов отсутствия (2000)")
                c.execute("INSERT INTO aureiya_personal_leaves(start_date,end_date,kind) VALUES(?,?,?)",
                          (start.isoformat(),end.isoformat(),kind))
                selected=start
            elif action == "schedule_leave_remove":
                item=data.get("id")
                if type(item) is not int or item<1 or c.execute("DELETE FROM aureiya_personal_leaves WHERE id=?",(item,)).rowcount!=1:
                    raise ValueError("Период отсутствия не найден")
            return self._config(c,today,selected)

    @staticmethod
    def _task_rows(c,first,last,active_only=True,group="all"):
        """One bounded query for the entire period, including spanning events."""
        begin,finish=iso(_bounds(first)),iso(_bounds(last+timedelta(days=1)))
        params=(ATTENDANT,first.isoformat(),last.isoformat(),finish,begin,begin,finish)
        where="agent=? " + ("AND status IN ('open','in_progress') " if active_only else "") + """AND
                 ((all_day_date BETWEEN ? AND ?) OR
                  (start_at IS NOT NULL AND start_at<? AND due_at>?) OR
                  (start_at IS NULL AND due_at>=? AND due_at<?))"""
        # Calendar groups are explicit task metadata. During migration from
        # older databases the new default is personal, never inferred.
        columns={r["name"] for r in c.execute("PRAGMA table_info(work_tasks)")}
        group_expr="calendar_group" if "calendar_group" in columns else "'personal' AS calendar_group"
        if group!="all":
            if "calendar_group" in columns:
                where+=" AND calendar_group=?"
                params+= (group,)
            elif group!="personal":
                return [],False
        rows=c.execute(f"""SELECT id,title,start_at,due_at,all_day_date,duration_minutes,status,priority,category,{group_expr}
                           FROM work_tasks WHERE {where}
                           ORDER BY COALESCE(start_at,due_at,all_day_date),id LIMIT ?""",(*params,LIMIT+1)).fetchall()
        return rows[:LIMIT],len(rows)>LIMIT

    @staticmethod
    def _classify(row):
        if row["all_day_date"]:
            return "all_day",_day(row["all_day_date"]),None
        if row["start_at"]:
            start=_stamp(row["start_at"]); duration=row["duration_minutes"]
            if type(duration) is not int or not 1<=duration<=10080:
                raise ValueError()
            finish=start+timedelta(minutes=duration)
            return "scheduled",start,finish
        return "deadline",_stamp(row["due_at"]),None

    def _read_period(self,first,last,now,active_only=True,group="all"):
        with self.db() as c:
            c.execute("BEGIN IMMEDIATE")
            expansion=expand_series(c,last,now)
            config=self._config(c,now.astimezone(LOCAL).date(),first)
            rows,truncated=self._task_rows(c,first,last,active_only,group)
        return expansion,config,rows,truncated

    def year(self,year,now,group="all"):
        first,last=date(year,1,1),date(year,12,31)
        expanded,config,rows,truncated=self._read_period(first,last,now,False,group)
        weekly=config["weekly"]
        overrides={r["date"]:r["intervals"] for r in config["overrides"]}
        raw={}
        for i in range((last-first).days+1):
            d=first+timedelta(days=i)
            raw[d]={"parts":[],"scheduled_count":0,"deadline_count":0,"all_day_count":0,
                    "task_count":0,"active_count":0,"done_count":0,"cancelled_count":0}
        invalid=0
        for row in rows:
            try:
                kind,start,finish=self._classify(row)
                active=row["status"] in ("open","in_progress")
                counter="active_count" if active else "done_count" if row["status"]=="done" else "cancelled_count"
                if kind=="scheduled":
                    # Exact seconds represented as fractions of a minute until
                    # aggregate rounding; never double-count overlapping tasks.
                    d=max(first,start.date())
                    while d<=last and _bounds(d)<finish:
                        begin=_bounds(d); end=begin+timedelta(days=1)
                        a=max(start,begin); b=min(finish,end)
                        if a<b:
                            raw[d]["task_count"]+=1
                            raw[d][counter]+=1
                            if active:
                                raw[d]["parts"].append(((a-begin).total_seconds()/60,(b-begin).total_seconds()/60))
                                raw[d]["scheduled_count"]+=1
                        d+=timedelta(days=1)
                else:
                    day=start if kind=="all_day" else start.date()
                    if day in raw:
                        raw[day]["task_count"]+=1
                        raw[day][counter]+=1
                        if active:
                            raw[day]["all_day_count" if kind=="all_day" else "deadline_count"]+=1
            except (TypeError,ValueError,OverflowError):
                invalid+=1
        incomplete=bool(truncated or invalid or expanded["pending"])
        days=[]
        for d,entry in raw.items():
            cap=self._capacity(d,weekly,overrides,config["leaves"])
            capacity=cap["capacity_minutes"]; parts=_union(entry.pop("parts"))
            planned=_size(parts)
            outside=None if capacity is None else max(0,planned-_intersection(parts,_pairs(cap["intervals"])))
            overload=None if capacity is None else max(0,planned-capacity)
            has_items=entry["active_count"]>0
            status=("unknown" if capacity is None else "overload" if outside or overload else
                    "planned" if has_items else "off" if capacity==0 else "free")
            days.append({"date":d.isoformat(),**entry,"capacity_minutes":capacity,
                         "planned_minutes":round(planned,2),"outside_minutes":None if outside is None else round(outside,2),
                         "overload_minutes":None if overload is None else round(overload,2),
                         "status":status,"incomplete":incomplete,"leave_kind":cap["leave_kind"]})
        known=[x for x in days if x["capacity_minutes"] is not None]
        totals={"known_days":len(known),"unknown_days":len(days)-len(known),
                "capacity_minutes":sum(x["capacity_minutes"] for x in known),
                "planned_minutes":round(sum(x["planned_minutes"] for x in days),2),
                "outside_minutes":round(sum(x["outside_minutes"] for x in known),2) if known else None,
                "overload_minutes":round(sum(x["overload_minutes"] for x in known),2) if known else None,
                "overload_days":sum(x["status"]=="overload" for x in days),
                "scheduled_count":sum(x["scheduled_count"] for x in days),
                "deadline_count":sum(x["deadline_count"] for x in days),
                "all_day_count":sum(x["all_day_count"] for x in days),
                **{k:sum(x[k] for x in days) for k in ("task_count","active_count","done_count","cancelled_count")}}
        return {"year":year,"calendar_group":group,"days":days,"totals":totals,"configured":config["configured"],"timezone":"UTC+10",
                "recurrence_pending":bool(expanded["pending"]),"truncated":incomplete,"invalid_count":invalid,
                "note":NOTE+(" Нагрузка ограничена выбранной группой, не всей активностью." if group!="all" else "")+" Нагрузка только по открытым задачам; история завершённых и отменённых показана отдельно. Счётчики относятся к дням присутствия задачи, а не уникальным задачам; переходящий интервал учитывается в каждом дне. Пересекающиеся интервалы объединены; сроки без длительности и дела на весь день считаются отдельно. "+
                ("Расчёт неполный: повторите загрузку или проверьте данные." if incomplete else "")}

    def upcoming(self,first,days,offset,limit,now,group="all"):
        last=first+timedelta(days=days-1)
        expanded,config,rows,truncated=self._read_period(first,last,now,group=group)
        tasks=[]; invalid=0
        for row in rows:
            try:
                kind,start,finish=self._classify(row)
                local_day=start if kind=="all_day" else start.date()
                if kind=="scheduled":
                    if finish<=_bounds(first) or start>=_bounds(last+timedelta(days=1)):
                        continue
                elif not first<=local_day<=last:
                    continue
                task=dict(row,kind=kind,date=max(first,local_day).isoformat())
                tasks.append(task)
            except (TypeError,ValueError,OverflowError):
                invalid+=1
        tasks.sort(key=lambda t:(t["date"],t["kind"]!="all_day",t["start_at"] or t["due_at"] or "",t["id"]))
        counts={k:sum(t["kind"]==k for t in tasks) for k in ("scheduled","deadline","all_day")}
        incomplete=bool(truncated or invalid or expanded["pending"])
        return {"date":first.isoformat(),"calendar_group":group,"end_date":last.isoformat(),"days":days,"offset":offset,"limit":limit,
                "tasks":tasks[offset:offset+limit],"total":len(tasks),"counts":counts,
                "has_more":offset+limit<len(tasks),"timezone":"UTC+10","invalid_count":invalid,
                "recurrence_pending":bool(expanded["pending"]),"truncated":incomplete,
                "note":"Только открытые задачи на выбранные даты UTC+10, включая переходящие через полночь. "+
                ("Расчёт неполный; повторите загрузку." if incomplete else "")}
