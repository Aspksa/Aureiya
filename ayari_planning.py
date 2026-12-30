"""Deterministic local planning for Ayari. No model calls, no schedule writes.

Calendar calculations distinguish known task deadlines from estimated work blocks;
actual meetings, personal shifts and availability cannot be inferred. Proposed
schedule slots are advisory and never change work_tasks. Owner-confirmed learning
stores auditable correction events in its own local table.
"""
from __future__ import annotations

from contextlib import contextmanager, closing
from datetime import date, datetime, time, timedelta, timezone
import re
import sqlite3
import uuid
from ayari_tasks import expand_series

ATTENDANT='attendant'
ROLES=('empress','elder','younger',ATTENDANT)
PRIORITY={'high':0,'normal':1,'low':2}
ACTIVE=('open','in_progress')
WEEKDAYS={'понедельник':0,'вторник':1,'среда':2,'среду':2,'четверг':3,
          'пятница':4,'пятницу':4,'суббота':5,'субботу':5,'воскресенье':6}
MONTHS={name:n for n,name in enumerate(('января','февраля','марта','апреля','мая','июня','июля',
                                         'августа','сентября','октября','ноября','декабря'),1)}
LIMIT=100


def _now():
    return datetime.now(timezone.utc)


def _tz(offset_minutes):
    if type(offset_minutes) is not int or not -720<=offset_minutes<=840:
        raise ValueError('Неверный часовой пояс')
    return timezone(timedelta(minutes=offset_minutes))


def _iso(dt):
    return dt.astimezone(timezone.utc).isoformat(timespec='seconds')


def _strict_day(value,default):
    if value is None or value=='':
        return default
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        raise ValueError('Дата должна быть ГГГГ-ММ-ДД')
    try:
        result=date.fromisoformat(value)
        if not 1900<=result.year<=2200:
            raise ValueError()
    except (ValueError,OverflowError):
        raise ValueError('Неверная дата') from None
    return result


def _clock(value, label='Время'):
    if not isinstance(value,str) or not re.fullmatch(r'\d{1,2}:\d{2}',value):
        raise ValueError(f'{label}: формат ЧЧ:ММ')
    hour,minute=map(int,value.split(':'))
    try:
        return time(hour,minute)
    except ValueError:
        raise ValueError(f'{label}: неверное время') from None


def _parse_iso(value):
    if not isinstance(value,str) or len(value)>40:
        raise ValueError('Точный срок должен содержать часовой пояс')
    try:
        dt=datetime.fromisoformat(value.replace('Z','+00:00'))
        if dt.tzinfo is None or dt.utcoffset() is None or not 1900<=dt.year<=2200:
            raise ValueError()
        return dt.astimezone(timezone.utc)
    except (ValueError,OverflowError):
        raise ValueError('Точный срок должен содержать часовой пояс') from None


def parse_date(text,offset_minutes=600,now=None):
    """Strict Russian date phrase, optional exact clock. Date-only has no due_at.

    Weekday means next occurrence including today; a relative past clock today
    raises rather than silently moving a date. Exact historical dates are allowed
    for lookup/explicit owner review. All returned dates are in selected timezone.
    """
    tz=_tz(offset_minutes)
    now=now or _now()
    if not isinstance(now,datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Требуется исходное время с часовым поясом')
    local=now.astimezone(tz)
    if not isinstance(text,str) or not text.strip() or len(text)>120:
        raise ValueError('Укажите дату отдельно, например «завтра в 15:30»')
    phrase=' '.join(text.casefold().replace('ё','е').strip().split())
    # ISO datetime explicitly providing a zone (not a guessed time).
    if re.fullmatch(r'\d{4}-\d{2}-\d{2}t\d{2}:\d{2}(?::00)?(?:z|[+-]\d{2}:\d{2})?',phrase):
        try:
            candidate=datetime.fromisoformat(phrase.replace('t','T').replace('z','Z'))
            if candidate.tzinfo is None:
                candidate=candidate.replace(tzinfo=tz)
            value=_parse_iso(candidate.isoformat()).astimezone(tz)
        except (ValueError,OverflowError):
            raise ValueError('Неверная календарная дата или время') from None
        return {'date':value.date().isoformat(),'time':value.strftime('%H:%M'),'due_at':_iso(value),
                'offset_minutes':offset_minutes,'kind':'datetime'}
    # One date token sequence followed by an optional exact time. Restrict bare
    # hours to explicit "в" or "часов"; standalone "9" is not a clock.
    date_pattern=(r'(?P<day>сегодня|завтра|послезавтра|(?:в |во )?(?:'+
                  '|'.join(WEEKDAYS)+r')|\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2} (?:'+
                  '|'.join(MONTHS)+r') \d{4})')
    time_pattern=(r'(?:\s+(?:(?:в\s+)?(?P<clock>\d{1,2}:\d{2})|в\s+(?P<hour>\d{1,2})(?:\s+час(?:а|ов)?(?:\s+(?P<minute>\d{1,2})\s+минут(?:а|ы)?)?)?|(?P<hourword>\d{1,2})\s+час(?:а|ов)?))?')
    match=re.fullmatch(date_pattern+time_pattern,phrase)
    if not match:
        raise ValueError('Дата неоднозначна или неизвестна. Укажите «сегодня», «завтра», день недели или точную дату с годом; время отдельно, например «в 14:30».')
    day_text=match.group('day')
    relative=day_text in ('сегодня','завтра','послезавтра')
    week=day_text.removeprefix('в ').removeprefix('во ')
    try:
        if relative:
            chosen=local.date()+timedelta(days={'сегодня':0,'завтра':1,'послезавтра':2}[day_text])
        elif week in WEEKDAYS:
            chosen=local.date()+timedelta(days=(WEEKDAYS[week]-local.weekday())%7)
        elif '-' in day_text:
            chosen=date.fromisoformat(day_text)
        elif '.' in day_text:
            d,m,y=map(int,day_text.split('.')); chosen=date(y,m,d)
        else:
            d,m,y=day_text.split(); chosen=date(int(y),MONTHS[m],int(d))
        if not 1900<=chosen.year<=2200:
            raise ValueError()
    except (ValueError,OverflowError):
        raise ValueError('Неверная календарная дата') from None
    clock=None
    if match.group('clock'):
        clock=_clock(match.group('clock'))
    elif match.group('hour') is not None or match.group('hourword') is not None:
        hour=match.group('hour') or match.group('hourword')
        clock=_clock(f'{int(hour):02}:{int(match.group("minute") or 0):02}')
    when=datetime.combine(chosen,clock,tz) if clock is not None else None
    if when is not None and (relative or week in WEEKDAYS) and when<local.replace(second=0,microsecond=0):
        raise ValueError('Указанное время уже прошло. Уточните дату или время.')
    return {'date':chosen.isoformat(),'time':clock.strftime('%H:%M') if clock is not None else None,
            'due_at':_iso(when) if when is not None else None,'offset_minutes':offset_minutes,
            'kind':'datetime' if when is not None else 'date'}


def _duration(value, label='Длительность'):
    if type(value) is not int or not 5<=value<=480:
        raise ValueError(f'{label}: от 5 до 480 минут')
    return value


def _day_bounds(day,tz):
    begin=datetime.combine(day,time.min,tz)
    return begin,begin+timedelta(days=1)


def _public_task(row):
    # Only scheduler fields; never expose notes from other components.
    return {key:row[key] for key in ('id','title','due_at','priority','status','created_at','updated_at','completed_at','assigned_by') if key in row.keys()}


class Planner:
    def __init__(self,path):
        self.path=str(path)
        with self.db() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS aureiya_time_corrections(
                   id TEXT PRIMARY KEY, agent TEXT NOT NULL, task_id INTEGER NOT NULL,
                   previous_due_at TEXT NOT NULL, corrected_due_at TEXT NOT NULL,
                   source_updated_at TEXT NOT NULL, offset_minutes INTEGER NOT NULL,
                   local_time TEXT NOT NULL, field TEXT NOT NULL, capture_id TEXT NOT NULL UNIQUE,
                   previous_source_updated_at TEXT NOT NULL, created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                   UNIQUE(agent,task_id,previous_due_at,corrected_due_at,source_updated_at,offset_minutes,field)
                );
                CREATE INDEX IF NOT EXISTS aureiya_corrections_agent
                ON aureiya_time_corrections(agent,active,task_id);
                CREATE TABLE IF NOT EXISTS aureiya_time_capture(
                   token TEXT PRIMARY KEY, agent TEXT NOT NULL, task_id INTEGER NOT NULL,
                   field TEXT NOT NULL, previous_at TEXT NOT NULL, source_updated_at TEXT NOT NULL,
                   offset_minutes INTEGER NOT NULL, created_at TEXT NOT NULL, expires_at TEXT NOT NULL,
                   consumed_id TEXT
                )
            ''')

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path,timeout=8)) as c:
            c.row_factory=sqlite3.Row
            with c:
                yield c

    @staticmethod
    def _access(agent,action):
        if not isinstance(agent,str) or agent not in ROLES:
            raise ValueError('Неизвестная личность')
        if action!='parse' and agent!=ATTENDANT:
            raise ValueError('Личное планирование доступно только Аяри')

    def action(self,agent,action,data):
        self._access(agent,action)
        if not isinstance(data,dict):
            raise ValueError('Ожидаются параметры действия')
        offset=data.get('offset_minutes',600)
        tz=_tz(offset)
        now=_now(); local=now.astimezone(tz)
        if action=='parse':
            return parse_date(data.get('text'),offset,now=now)
        if action=='preferences':
            with self.db() as c:
                c.execute('BEGIN')
                return self._preferences(c,offset)
        if action=='correction_prepare':
            return self._capture(data,now,offset)
        if action=='correction':
            return self._correction(data,now,offset)
        if action=='revoke':
            return self._revoke(data)
        day=_strict_day(data.get('date'),local.date())
        if action=='analytics':
            days=data.get('days',14)
            if type(days) is not int or days not in (14,30):
                raise ValueError('Период аналитики: 14 или 30 дней')
            duration=_duration(data.get('duration_minutes',30))
            materialized=self._expand(day+timedelta(days=1),now)
            with self.db() as c:
                c.execute('BEGIN')
                result=self._analytics(c,day,days,tz,now,offset,duration)
            return self._apply_materialization(result,materialized)
        if action=='queue':
            # Current urgency uses the actual clock, not the selected view date.
            # Materialize known near-term repeats even when browsing an older date.
            materialized=self._expand(max(day+timedelta(days=1),local.date()+timedelta(days=2)),now)
            with self.db() as c:
                c.execute('BEGIN')
                result=self._smart_queue(c,day,tz,now,offset)
            return self._apply_materialization(result,materialized)
        if action=='priorities':
            materialized=self._expand(day+timedelta(days=1),now)
            with self.db() as c:
                c.execute('BEGIN')
                result=self._priorities(c,day,tz,now,offset)
            return self._apply_materialization(result,materialized)
        if action in ('conflicts','slots','plan','workload','morning','evening'):
            duration=_duration(data.get('duration_minutes',30))
            begin_clock=_clock(data.get('start','09:00'),'Начало периода')
            end_clock=_clock(data.get('end','18:00'),'Конец периода')
            if begin_clock>=end_clock:
                raise ValueError('Конец периода должен быть позже начала')
            # Materialize confirmed repeating templates before the read-only
            # snapshot. An extra day covers fixed UTC+10 series at other offsets.
            horizon=day+timedelta(days=7 if action in ('plan','workload') else 1)
            materialized=self._expand(horizon,now)
            with self.db() as c:
                c.execute('BEGIN')
                if action=='workload':
                    result=self._workload(c,day,tz,now,offset,duration)
                elif action in ('morning','evening'):
                    result=self._report(c,action,day,tz,now,offset,duration)
                else:
                    result=self._schedule(c,action,day,tz,now,offset,duration,begin_clock,end_clock)
            return self._apply_materialization(result,materialized)
        raise ValueError('Неизвестное действие планирования')

    def _expand(self,horizon,now):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return expand_series(c,horizon,now)

    @staticmethod
    def _apply_materialization(result,materialized):
        pending=bool(materialized['pending'])
        result.update(recurrence_pending=pending,generated_occurrences=materialized['generated'])
        if pending:
            result['truncated']=True
            if 'schedule_complete' in result:
                result['schedule_complete']=False
                for day_row in result.get('days',[]): day_row['incomplete']=True
            if 'counts_complete' in result:
                result['counts_complete']=False
            result['note']+=' Повторения ещё не полностью развёрнуты; расчёт неполный. Повторите запрос для следующей порции.'
            # Never recommend a slot whose absence of conflicts is unverified.
            if 'slots' in result:
                result['slots']=[]; result['free_windows']=[]; result['free_window_count']=None
                result['proposed_schedule']=[]
                result['note']+=' Свободные окна не предлагаются.'
            if 'workload' in result:
                result['workload']['truncated']=True
            if 'priorities' in result:
                result['priorities']['truncated']=True
        return result

    @staticmethod
    def _active_where():
        return "agent=? AND status IN ('open','in_progress')"

    @staticmethod
    def _interval_where():
        # Only actual scheduled intervals count as occupied. Due-only and all-day
        # dates never become invented appointments.
        return ("agent=? AND status IN ('open','in_progress') AND start_at IS NOT NULL "
                "AND duration_minutes IS NOT NULL AND duration_minutes>0 AND start_at<? "
                "AND CAST(strftime('%s',start_at) AS INTEGER)+duration_minutes*60>CAST(strftime('%s',?) AS INTEGER)")

    def _intervals(self,c,day,tz):
        begin,end=_day_bounds(day,tz)
        where=self._interval_where(); params=(ATTENDANT,_iso(end),_iso(begin))
        count=c.execute(f'SELECT COUNT(*) FROM work_tasks WHERE {where}',params).fetchone()[0]
        rows=c.execute(f'''SELECT id,title,due_at,priority,status,start_at,duration_minutes,all_day_date,updated_at,assigned_by
            FROM work_tasks WHERE {where} ORDER BY start_at,id LIMIT ?''',(*params,1000)).fetchall()
        intervals=[]; invalid=0
        for row in rows:
            try:
                start=_parse_iso(row['start_at']).astimezone(tz)
                duration=row['duration_minutes']
                if type(duration) is not int or not 1<=duration<=10080:
                    raise ValueError()
                finish=start+timedelta(minutes=duration)
                if finish<=begin or start>=end:
                    continue
                task=_public_task(row)
                task.update(start_at=_iso(start),end_at=_iso(finish),duration_minutes=duration,
                            all_day_date=row['all_day_date'])
                intervals.append((max(start,begin),min(finish,end),task))
            except (ValueError,TypeError,OverflowError):
                invalid+=1
        return intervals,count>len(rows) or bool(invalid),count,invalid

    @staticmethod
    def _window(start,end):
        return {'start':start.strftime('%H:%M'),'end':end.strftime('%H:%M') if end.date()==start.date() else '24:00',
                'start_at':_iso(start),'end_at':_iso(end),'minutes':int((end-start).total_seconds()//60)}

    def _conflicts(self,intervals):
        # Sweep clipped intervals. Ends before starts at a boundary; touching
        # appointments are not overlapping. Report actual overlapping groups.
        events={}
        for start,end,task in intervals:
            events.setdefault(start,([],[]))[0].append(task)
            events.setdefault(end,([],[]))[1].append(task)
        active={}; previous=None; groups=[]
        for point,(starts,ends) in sorted(events.items()):
            if previous is not None and previous<point and len(active)>=2:
                ids=tuple(sorted(active))
                if groups and groups[-1][1]==previous and groups[-1][2]==ids:
                    groups[-1]=(groups[-1][0],point,ids,groups[-1][3])
                else:
                    groups.append((previous,point,ids,[active[i] for i in ids]))
            for task in ends:
                active.pop(task['id'],None)
            for task in starts:
                active[task['id']]=task
            previous=point
        # Cap payload even if many intervals overlap. Counts are separate.
        items=[{**self._window(a,b),'task_count':len(tasks),'tasks':tasks[:30],
                'tasks_truncated':len(tasks)>30} for a,b,_,tasks in groups[:LIMIT]]
        return items,len(groups)

    @staticmethod
    def _gaps(intervals,start,end):
        if start>=end:
            return []
        occupied=sorted((max(a,start),min(b,end)) for a,b,_ in intervals if a<end and b>start)
        gaps=[]; cursor=start
        for a,b in occupied:
            if a>cursor:
                gaps.append((cursor,a))
            cursor=max(cursor,b)
        if cursor<end:
            gaps.append((cursor,end))
        return gaps

    @staticmethod
    def _unplaced(c,day,tz,duration):
        begin,end=_day_bounds(day,tz)
        params=(ATTENDANT,_iso(begin),_iso(end),day.isoformat())
        where="""agent=? AND status IN ('open','in_progress') AND start_at IS NULL
          AND ((due_at>=? AND due_at<?) OR all_day_date=?)"""
        stats=c.execute(f'''SELECT COUNT(*) AS n,COALESCE(SUM(CASE WHEN duration_minutes BETWEEN 5 AND 480
            THEN duration_minutes ELSE ? END),0) AS estimated FROM work_tasks WHERE {where}''',(duration,*params)).fetchone()
        rows=c.execute(f'''SELECT id,title,due_at,priority,status,all_day_date,duration_minutes,updated_at,assigned_by
            FROM work_tasks WHERE {where} ORDER BY CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
            due_at IS NULL,due_at,id LIMIT ?''',(*params,LIMIT)).fetchall()
        tasks=[]
        for row in rows:
            d=row['duration_minutes']; known=type(d) is int and 5<=d<=480
            tasks.append({**_public_task(row),'all_day_date':row['all_day_date'],
                         'estimated_minutes':d if known else duration,'estimate_source':'entered_duration' if known else 'default_estimate',
                         'reason':'Время начала не задано; срок не является занятым интервалом'})
        return tasks,stats['n'],stats['estimated']

    def _priorities(self,c,day,tz,now,offset):
        begin,end=_day_bounds(day,tz); local_today=now.astimezone(_tz(600)).date().isoformat()
        where=self._active_where()
        total=c.execute(f'SELECT COUNT(*) FROM work_tasks WHERE {where}',(ATTENDANT,)).fetchone()[0]
        # Deterministic ranking: overdue, high priority, selected-day tasks,
        # ongoing status, then known deadline. Earlier deadlines win ties.
        rows=c.execute(f'''SELECT id,title,due_at,priority,status,created_at,updated_at,completed_at,assigned_by,
            all_day_date,start_at,duration_minutes,
            ((due_at IS NOT NULL AND due_at<?) OR (all_day_date IS NOT NULL AND all_day_date<?)) AS late,
            ((due_at IS NOT NULL AND due_at>=? AND due_at<?) OR all_day_date=?) AS chosen_day
            FROM work_tasks WHERE {where}
            ORDER BY late DESC,CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,
            chosen_day DESC,status='in_progress' DESC,(due_at IS NULL AND all_day_date IS NULL),
            COALESCE(due_at,all_day_date),id LIMIT ?''',(_iso(now),local_today,_iso(begin),_iso(end),day.isoformat(),ATTENDANT,LIMIT)).fetchall()
        tasks=[]
        for row in rows:
            reasons=[]
            if row['late']: reasons.append('Просрочено')
            if row['priority']=='high': reasons.append('Высокий приоритет')
            if row['chosen_day']: reasons.append('Срок на выбранный день')
            if row['status']=='in_progress': reasons.append('Уже в работе')
            if not row['due_at'] and not row['all_day_date']: reasons.append('Без срока')
            tasks.append({**_public_task(row),'all_day_date':row['all_day_date'],'start_at':row['start_at'],
                          'duration_minutes':row['duration_minutes'],'overdue':bool(row['late']),
                          'reason':' · '.join(reasons) or 'Ближайшие дела по сроку'})
        return {'date':day.isoformat(),'offset_minutes':offset,'tasks':tasks,'total':total,
                'truncated':len(tasks)<total,'note':'Очередь предложена по срокам, приоритету и текущему статусу. Порядок и сроки задач не изменены.'}

    def _repeat_note(self,c,day):
        # The explicit planner request materializes already-confirmed recurrence
        # templates in preflight; incomplete expansion is flagged separately.
        return 'Отражены только сохранённые локальные задачи и материализованные повторения. Внешние встречи и личные смены не загружены.'

    def _place_tasks(self,tasks,gaps,tz):
        # Earliest exact deadline first, then explicit priority. All-day tasks
        # are given an estimated duration only for these proposed placements.
        available=list(gaps); proposed=[]; missed=[]
        ordered=sorted(tasks,key=lambda r:(r['due_at'] is None,r['due_at'] or '',PRIORITY.get(r['priority'],1),r['id']))
        for task in ordered:
            length=timedelta(minutes=task['estimated_minutes'])
            deadline=_parse_iso(task['due_at']).astimezone(tz) if task['due_at'] else None
            for i,(a,b) in enumerate(available):
                finish=a+length
                if finish<=b and (deadline is None or finish<=deadline):
                    proposed.append({**self._window(a,finish),'task':task,'suggestion':True,
                                     'estimate_source':task['estimate_source']})
                    if finish==b: available.pop(i)
                    else: available[i]=(finish,b)
                    break
            else:
                missed.append({'task':task,'reason':'Нет подходящего окна до точного срока' if deadline else 'Нет окна нужной длительности'})
        return proposed,missed

    def _schedule(self,c,action,day,tz,now,offset,duration,begin_clock,end_clock):
        intervals,incomplete,count,invalid=self._intervals(c,day,tz)
        conflicts,conflict_count=self._conflicts(intervals)
        unplaced,unplaced_count,estimated=self._unplaced(c,day,tz,duration)
        begin=datetime.combine(day,begin_clock,tz); end=datetime.combine(day,end_clock,tz)
        # No recommendation in the past; round a live current minute up to the
        # next minute only when seconds were present, not to an arbitrary hour.
        local=now.astimezone(tz)
        if local>begin:
            begin=local.replace(second=0,microsecond=0)+(timedelta(minutes=1) if local.second or local.microsecond else timedelta())
        gaps=[] if incomplete else self._gaps(intervals,begin,end)
        prefs=self._preferences(c,offset)['patterns']
        active=[p for p in prefs if p['active']]
        candidates={}; step=timedelta(minutes=duration)
        for a,b in gaps:
            cursor=a
            # A bounded, non-overlapping candidate series per free window.
            for _ in range(12):
                if cursor+step>b: break
                candidates[cursor]=False; cursor+=step
            for pref in active:
                desired=datetime.combine(day,_clock(pref['time']),tz)
                if pref['field']=='due': desired-=step
                if a<=desired and desired+step<=b:
                    candidates[desired]=True
        ordered=sorted(candidates,key=lambda x:(not candidates[x],x))[:12]
        slots=[{**self._window(a,a+step),'suggestion':True,'preference_match':candidates[a]} for a in ordered]
        note=('Конфликты только между реальными активными интервалами с началом и длительностью. '
              'Свободные окна — предложения между известными интервалами, а не гарантия свободного времени. Даты на весь день относятся к UTC+10. '
              'Задачи без времени начала остаются отдельно; их длительность оценочная, если не введена владельцем. '
              +self._repeat_note(c,day))
        if incomplete:
            note+=' Часть интервалов не удалось проверить; свободные окна не предлагаются.'
        result={'date':day.isoformat(),'offset_minutes':offset,'conflicts':conflicts,'conflict_count':conflict_count,
                'interval_count':count,'invalid_count':invalid,'slots':slots,
                'free_windows':[self._window(a,b) for a,b in gaps[:LIMIT]],'free_window_count':len(gaps),
                'unplaced':unplaced,'unplaced_count':unplaced_count,'estimated_minutes':estimated,
                'duration_minutes':duration,'truncated':incomplete or conflict_count>len(conflicts) or unplaced_count>len(unplaced) or len(gaps)>LIMIT,
                'note':note}
        if action=='plan':
            proposals,missed=self._place_tasks(unplaced,gaps,tz) if not incomplete else ([],[])
            result.update(proposed_schedule=proposals,not_fitted=missed)
            result['note']+=' План распределяет выбранные дела сначала по ближайшему точному сроку, затем по приоритету. Это оценки для подтверждения, не изменения задач.'
            result.update(priorities=self._priorities(c,day,tz,now,offset),workload=self._workload(c,day,tz,now,offset,duration),
                          preferences=prefs,scheduled=[{**self._window(a,b),'task':t} for a,b,t in intervals[:LIMIT]])
            # Convenient flat list for basic UIs, with exact priorities object retained.
            result['tasks']=result['priorities']['tasks']
            result['truncated']=result['truncated'] or len(intervals)>LIMIT or result['priorities']['truncated']
        return result

    def _workload(self,c,day,tz,now,offset,duration):
        days=[]
        # A rolling seven-day window beginning on the selected calendar date.
        try: end_day=day+timedelta(days=6)
        except OverflowError: raise ValueError('Дата вне диапазона недели') from None
        for n in range(7):
            when=day+timedelta(days=n); begin,end=_day_bounds(when,tz)
            intervals,incomplete,count,invalid=self._intervals(c,when,tz)
            _,conflicts=self._conflicts(intervals)
            _,unplaced,estimate=self._unplaced(c,when,tz,duration)
            done=c.execute("SELECT COUNT(*) FROM work_tasks WHERE agent=? AND status='done' AND completed_at>=? AND completed_at<?",(ATTENDANT,_iso(begin),_iso(end))).fetchone()[0]
            scheduled=int(sum((b-a).total_seconds() for a,b,_ in intervals)//60)
            days.append({'date':when.isoformat(),'active_count':count+unplaced,'scheduled_count':count,
                         'unplaced_count':unplaced,'done_count':done,'scheduled_minutes':scheduled,
                         'estimated_minutes':estimate,'total_minutes':scheduled+estimate,'conflict_count':conflicts,
                         'incomplete':incomplete,'invalid_count':invalid})
        totals={key:sum(item[key] for item in days) for key in ('active_count','scheduled_count','unplaced_count','done_count',
                     'scheduled_minutes','estimated_minutes','total_minutes','conflict_count')}
        return {'start_date':day.isoformat(),'end_date':end_day.isoformat(),'offset_minutes':offset,
                'days':days,'totals':totals,'truncated':any(r['incomplete'] for r in days),
                'note':('Фактические часы взяты из заданных интервалов, незапланированные дела — отдельная оценка. '
                        'Перекрытия могут суммироваться, а переходящее через полночь дело учитывается в двух днях; счётчик недели не число уникальных задач. '+self._repeat_note(c,day))}

    def _report(self,c,period,day,tz,now,offset,duration):
        begin,end=_day_bounds(day,tz); stamp=_iso(now); today=now.astimezone(_tz(600)).date().isoformat()
        counts=c.execute('''SELECT COUNT(*) AS open,COALESCE(SUM((due_at IS NOT NULL AND due_at<?)
         OR (all_day_date IS NOT NULL AND all_day_date<?)),0) AS overdue
         FROM work_tasks WHERE agent=? AND status IN ('open','in_progress')''',(stamp,today,ATTENDANT)).fetchone()
        actual=c.execute("SELECT COUNT(*) FROM work_tasks WHERE agent=? AND status='done' AND completed_at>=? AND completed_at<?",(ATTENDANT,_iso(begin),_iso(end))).fetchone()[0]
        priorities=self._priorities(c,day,tz,now,offset)['tasks']
        rows=c.execute('''SELECT id,title,due_at,priority,status,completed_at,assigned_by FROM work_tasks
            WHERE agent=? AND status='done' AND completed_at>=? AND completed_at<? ORDER BY completed_at,id LIMIT ?''',(ATTENDANT,_iso(begin),_iso(end),LIMIT)).fetchall()
        completed=[_public_task(r) for r in rows]
        unplaced,unplaced_count,_=self._unplaced(c,day,tz,duration)
        intervals,incomplete,schedule_count,_=self._intervals(c,day,tz)
        _,conflict_count=self._conflicts(intervals)
        title='Утренний план' if period=='morning' else 'Вечерний отчёт'
        lines=[f'{title} · {day.isoformat()} · Аяри',f'Открыто сейчас: {counts["open"]}. Просрочено: {counts["overdue"]}.',
               f'На выбранный день: {schedule_count} заданных интервалов, {unplaced_count} дел без времени начала. Конфликтов: {conflict_count}.',
               f'Отмечено выполненными в выбранный день: {actual}.']
        if period=='evening' and completed:
            lines.append('Выполнено:'); lines.extend('• '+r['title'] for r in completed[:12])
        if priorities:
            lines.append('Ближайшие действия:'); lines.extend(f'• {r["title"]} — {r["reason"]}' for r in priorities[:12])
        else: lines.append('Открытых дел нет.')
        if incomplete: lines.append('Список интервалов неполный; сверьте календарь.')
        return {'period':period,'date':day.isoformat(),'text':'\n'.join(lines),'tasks':priorities[:12],
                'completed':completed,'counts':{'open':counts['open'],'overdue':counts['overdue'],'completed':actual,
                                                'scheduled':schedule_count,'unplaced':unplaced_count,'conflicts':conflict_count},
                'draft':True,'note':'Создано из текущих локальных данных. Это текст для просмотра, не отправленное письмо или фоновое уведомление.'}

    @staticmethod
    def _task_id(data):
        value=data.get('task_id')
        if type(value) is not int or value<1:
            raise ValueError('Укажите ID задачи Аяри')
        return value

    @staticmethod
    def _source_task(c,task_id):
        row=c.execute('''SELECT id,title,status,due_at,start_at,updated_at FROM work_tasks
            WHERE id=? AND agent=? AND status!='cancelled' ''',(task_id,ATTENDANT)).fetchone()
        if row is None:
            raise ValueError('Доступная задача Аяри не найдена')
        return row

    def _capture(self,data,now,offset):
        task_id=self._task_id(data); field=data.get('field','due')
        if field not in ('due','start'):
            raise ValueError('Выберите срок или время начала')
        stamp=_iso(now); token=uuid.uuid4().hex; column='due_at' if field=='due' else 'start_at'
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            row=self._source_task(c,task_id)
            if row['status'] not in ACTIVE or not row[column]:
                raise ValueError('Для урока нужно исправить существующее точное время активной задачи')
            previous=_iso(_parse_iso(row[column]))
            c.execute('DELETE FROM aureiya_time_capture WHERE expires_at<? AND consumed_id IS NULL',(stamp,))
            c.execute('''INSERT INTO aureiya_time_capture(token,agent,task_id,field,previous_at,source_updated_at,
                offset_minutes,created_at,expires_at) VALUES(?,?,?,?,?,?,?,?,?)''',
                (token,ATTENDANT,task_id,field,previous,row['updated_at'],offset,stamp,_iso(now+timedelta(minutes=15))))
            return {'token':token,'task_id':task_id,'field':field,'previous_at':previous,
                    'source_updated_at':row['updated_at'],'expires_at':_iso(now+timedelta(minutes=15))}

    def _correction(self,data,now,offset):
        task_id=self._task_id(data)
        if data.get('confirm') is not True:
            raise ValueError('Подтвердите сохранение урока из исправленного времени')
        token=data.get('token')
        if not isinstance(token,str) or not re.fullmatch(r'[a-f0-9]{32}',token):
            raise ValueError('Сначала зафиксируйте прежнее время до изменения задачи')
        expected=data.get('expected_updated_at')
        if not isinstance(expected,str) or not expected or len(expected)>50:
            raise ValueError('Не указана версия изменённой задачи')
        # Exactly one explicit pair of times, no ambiguous choice.
        fields=[]
        for field in ('due','start'):
            if f'previous_{field}_at' in data or f'corrected_{field}_at' in data:
                fields.append(field)
        if len(fields)!=1:
            raise ValueError('Укажите прежнее и исправленное время одного типа')
        field=fields[0]
        previous=_iso(_parse_iso(data.get(f'previous_{field}_at')))
        corrected=_iso(_parse_iso(data.get(f'corrected_{field}_at')))
        tz=_tz(offset)
        old_time=_parse_iso(previous).astimezone(tz).strftime('%H:%M')
        new_time=_parse_iso(corrected).astimezone(tz).strftime('%H:%M')
        if old_time==new_time:
            raise ValueError('Изменение только даты не показывает предпочтение времени суток')
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            capture=c.execute('SELECT * FROM aureiya_time_capture WHERE token=? AND agent=?',(token,ATTENDANT)).fetchone()
            if not capture or capture['task_id']!=task_id or capture['field']!=field or capture['offset_minutes']!=offset or capture['previous_at']!=previous:
                raise ValueError('Исходное время не совпадает с зафиксированной версией')
            row=self._source_task(c,task_id)
            column='due_at' if field=='due' else 'start_at'
            if row['updated_at']!=expected or not row[column] or _iso(_parse_iso(row[column]))!=corrected:
                raise ValueError('Исправленное время не совпадает с текущей задачей')
            if capture['consumed_id']:
                event=c.execute('SELECT * FROM aureiya_time_corrections WHERE id=?',(capture['consumed_id'],)).fetchone()
                if event is None or event['corrected_due_at']!=corrected or event['source_updated_at']!=expected:
                    raise ValueError('Этот источник уже использован для другого исправления')
                return {'event':self._event(event,True),'preferences':self._preferences(c,offset),'duplicate':True}
            if capture['expires_at']<_iso(now):
                raise ValueError('Фиксация прежнего времени устарела. Начните новое исправление.')
            duplicate=c.execute('''SELECT * FROM aureiya_time_corrections WHERE agent=? AND task_id=?
                AND previous_due_at=? AND corrected_due_at=? AND source_updated_at=? AND offset_minutes=? AND field=?''',
                (ATTENDANT,task_id,previous,corrected,expected,offset,field)).fetchone()
            if duplicate is not None:
                c.execute('UPDATE aureiya_time_capture SET consumed_id=? WHERE token=?',(duplicate['id'],token))
                return {'event':self._event(duplicate,True),'preferences':self._preferences(c,offset),'duplicate':True}
            # New explicit correction of the same kind supersedes old evidence
            # from that task, so one task cannot inflate a repeated preference.
            c.execute('UPDATE aureiya_time_corrections SET active=0 WHERE agent=? AND task_id=? AND field=?',
                      (ATTENDANT,task_id,field))
            event_id=uuid.uuid4().hex
            c.execute('''INSERT INTO aureiya_time_corrections(id,agent,task_id,previous_due_at,corrected_due_at,source_updated_at,
                offset_minutes,local_time,field,capture_id,previous_source_updated_at,created_at)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',(event_id,ATTENDANT,task_id,previous,corrected,expected,offset,new_time,
                        field,token,capture['source_updated_at'],_iso(now)))
            c.execute('UPDATE aureiya_time_capture SET consumed_id=? WHERE token=?',(event_id,token))
            event=c.execute('SELECT * FROM aureiya_time_corrections WHERE id=?',(event_id,)).fetchone()
            return {'event':self._event(event,True),'preferences':self._preferences(c,offset),'duplicate':False}

    @staticmethod
    def _event(row,valid):
        result={key:row[key] for key in ('id','task_id','field','source_updated_at','previous_source_updated_at','offset_minutes','local_time','created_at')}
        # Field-specific aliases for the UI, plus general exact before/after text.
        result.update(previous_at=row['previous_due_at'],corrected_at=row['corrected_due_at'],
                      active=bool(row['active']),valid=bool(valid),source='captured_before_and_saved_after')
        result[f'previous_{row["field"]}_at']=row['previous_due_at']
        result[f'corrected_{row["field"]}_at']=row['corrected_due_at']
        return result

    def _preferences(self,c,offset):
        # An active event only contributes while its exact current task is present
        # and the corrected field still matches. This excludes cancelled/deleted
        # sources and changes that were not confirmed as lessons.
        valid_expr="""(t.id IS NOT NULL AND t.status!='cancelled' AND
            CASE e.field WHEN 'due' THEN t.due_at ELSE t.start_at END=e.corrected_due_at)"""
        base='FROM aureiya_time_corrections e LEFT JOIN work_tasks t ON t.id=e.task_id AND t.agent=e.agent WHERE e.agent=?'
        rows=c.execute(f'''SELECT e.*, {valid_expr} AS valid {base}
            ORDER BY e.created_at DESC,e.rowid DESC LIMIT ?''',(ATTENDANT,LIMIT)).fetchall()
        events=[self._event(r,r['valid'] and r['active']) for r in rows]
        total=c.execute(f'SELECT COUNT(*) {base}',(ATTENDANT,)).fetchone()[0]
        groups=c.execute(f'''SELECT e.field,e.local_time,COUNT(DISTINCT e.task_id) AS n
            {base} AND e.offset_minutes=? AND e.active=1 AND {valid_expr}
            GROUP BY e.field,e.local_time ORDER BY n DESC,e.field,e.local_time''',(ATTENDANT,offset)).fetchall()
        patterns=[]
        for group in groups:
            ids=[r[0] for r in c.execute(f'''SELECT DISTINCT e.task_id {base}
                AND e.offset_minutes=? AND e.active=1 AND {valid_expr}
                AND e.field=? AND e.local_time=? ORDER BY e.task_id LIMIT 100''',
                (ATTENDANT,offset,group['field'],group['local_time']))]
            patterns.append({'field':group['field'],'time':group['local_time'],'count':group['n'],
                             'task_ids':ids,'active':group['n']>=2,'sources_truncated':len(ids)<group['n']})
        return {'events':events,'patterns':patterns,'total':total,'truncated':total>len(events),
                'offset_minutes':offset,'note':('Предпочтение предлагается только после двух отдельных подтверждённых исправлений времени разных задач. '
                    'Сохранены снимок прежнего и точное текущее время; это не доказывает выполнение задачи или успех. '
                    'Урок можно отозвать. Расписание не изменяется автоматически.')}

    def _revoke(self,data):
        ident=data.get('id')
        if not isinstance(ident,str) or not re.fullmatch(r'[a-f0-9]{32}',ident):
            raise ValueError('Неверный ID урока времени')
        with self.db() as c:
            row=c.execute('SELECT id FROM aureiya_time_corrections WHERE id=? AND agent=?',(ident,ATTENDANT)).fetchone()
            if row is None: raise ValueError('Урок времени не найден')
            c.execute('UPDATE aureiya_time_corrections SET active=0 WHERE id=? AND agent=?',(ident,ATTENDANT))
            return {'ok':True,'id':ident}

    @staticmethod
    def _minutes(seconds):
        """Keep second-precision workload totals; do not truncate every day's minutes."""
        return round(seconds/60,2)

    @staticmethod
    def _overlap_stats(events):
        occupied=overlap=excess=groups=0
        active=0;last=None;in_overlap=False
        for point,delta in sorted(events.items()):
            if last is not None and point>last:
                length=point-last
                if active>0:
                    occupied+=length
                if active>1:
                    overlap+=length
                    excess+=(active-1)*length
                    if not in_overlap:
                        groups+=1
                    in_overlap=True
                else:
                    in_overlap=False
            active+=delta;last=point
        return occupied,overlap,excess,groups

    def _analytics(self,c,day,days,tz,now,offset,duration):
        """Exact local aggregates, bounded period, no arbitrary row truncation.

        Completion timestamps are actual persisted currently-done task records.
        Scheduled minutes are known planned allocations (including done), never
        measured hours worked. Occupied is a union; overlap is wall-clock time
        with >=2 simultaneous task intervals. Estimated minutes are distinct,
        for active unplaced date/deadline-only tasks on the respective day.
        """
        first=day-timedelta(days=days-1)
        begin=datetime.combine(first,time.min,tz)
        end=datetime.combine(day+timedelta(days=1),time.min,tz)
        begin_epoch=int(begin.timestamp());end_epoch=int(end.timestamp())
        day_rows=[];events=[]
        today=now.astimezone(tz).date()
        for n in range(days):
            current=first+timedelta(days=n)
            day_rows.append({'date':current.isoformat(),'completed_count':0,'scheduled_count':0,
                             'scheduled_seconds':0,'occupied_seconds':0,'overlap_seconds':0,
                             'overlap_excess_seconds':0,'estimated_minutes':0,'unplaced_count':0,
                             'conflict_count':0,'incomplete':False,'completion_future':current>today})
            events.append({})
        # One scan of actual known intervals over the whole selected range. Only
        # scalar times/IDs cross SQL, no private task text. Each interval touches
        # at most eight local calendar days (maximum validated duration: 7 days).
        valid="typeof(duration_minutes)='integer' AND duration_minutes BETWEEN 1 AND 10080 AND strftime('%s',start_at) IS NOT NULL"
        where="agent=? AND status IN ('open','in_progress','done') AND start_at IS NOT NULL"
        invalid=c.execute(f'''SELECT COUNT(*) FROM work_tasks WHERE {where} AND NOT COALESCE(({valid}),0)''',(ATTENDANT,)).fetchone()[0]
        # Missing start with unexpected stored duration also cannot be placed reliably.
        invalid+=c.execute("""SELECT COUNT(*) FROM work_tasks WHERE agent=? AND status IN ('open','in_progress','done')
            AND start_at IS NULL AND duration_minutes IS NOT NULL""",(ATTENDANT,)).fetchone()[0]
        rows=c.execute(f'''SELECT CAST(strftime('%s',start_at) AS INTEGER) AS start_sec,duration_minutes
            FROM work_tasks WHERE {where} AND {valid}
            AND CAST(strftime('%s',start_at) AS INTEGER)<?
            AND CAST(strftime('%s',start_at) AS INTEGER)+duration_minutes*60>?''',
            (ATTENDANT,end_epoch,begin_epoch))
        scheduled_unique=0
        for row in rows:
            lo=max(begin_epoch,row['start_sec']);hi=min(end_epoch,row['start_sec']+row['duration_minutes']*60)
            if hi<=lo:
                continue
            scheduled_unique+=1
            first_index=(lo-begin_epoch)//86400;last_index=(hi-1-begin_epoch)//86400
            for i in range(first_index,last_index+1):
                a=max(lo,begin_epoch+i*86400);b=min(hi,begin_epoch+(i+1)*86400)
                if b<=a:continue
                day_rows[i]['scheduled_count']+=1
                day_rows[i]['scheduled_seconds']+=b-a
                bucket=events[i]
                bucket[a]=bucket.get(a,0)+1
                bucket[b]=bucket.get(b,0)-1
        # Fixed offset in SQL, matching the API's explicit offset. All-day dates
        # remain their literal owner-calendar (UTC+10) date.
        shift=f'{offset:+d} minutes'
        completed=c.execute('''SELECT date(completed_at,?) AS day,COUNT(*) AS n FROM work_tasks
            WHERE agent=? AND status='done' AND completed_at>=? AND completed_at<? AND completed_at<=?
            GROUP BY day''',(shift,ATTENDANT,_iso(begin),_iso(end),_iso(now))).fetchall()
        for row in completed:
            if row['day']:
                idx=(date.fromisoformat(row['day'])-first).days
                if 0<=idx<days: day_rows[idx]['completed_count']=row['n']
        unplaced=c.execute('''SELECT COALESCE(all_day_date,date(due_at,?)) AS day,COUNT(*) AS n
            FROM work_tasks WHERE agent=? AND status IN ('open','in_progress') AND start_at IS NULL
            AND ((due_at>=? AND due_at<?) OR (all_day_date>=? AND all_day_date<=?)) GROUP BY day''',
            (shift,ATTENDANT,_iso(begin),_iso(end),first.isoformat(),day.isoformat())).fetchall()
        for row in unplaced:
            if row['day']:
                idx=(date.fromisoformat(row['day'])-first).days
                if 0<=idx<days:
                    day_rows[idx]['unplaced_count']=row['n']
                    # No valid metadata has a duration without a scheduled start;
                    # use the explicitly requested estimate for each unplaced task.
                    day_rows[idx]['estimated_minutes']=duration*row['n']
        second_fields=('scheduled_seconds','occupied_seconds','overlap_seconds','overlap_excess_seconds')
        for i,row in enumerate(day_rows):
            occupied,overlap,excess,groups=self._overlap_stats(events[i])
            row.update(occupied_seconds=occupied,overlap_seconds=overlap,overlap_excess_seconds=excess,
                       conflict_count=groups,incomplete=bool(invalid))
            for field in second_fields:
                row[field.replace('_seconds','_minutes')]=self._minutes(row[field])
        totals={key:sum(row[key] for row in day_rows) for key in ('completed_count','scheduled_count',
                'unplaced_count','estimated_minutes','conflict_count',*second_fields)}
        totals.update(completed_days=sum(row['completed_count']>0 for row in day_rows),
                      scheduled_unique_count=scheduled_unique,
                      undated_active_count=c.execute("""SELECT COUNT(*) FROM work_tasks WHERE agent=?
                          AND status IN ('open','in_progress') AND start_at IS NULL AND due_at IS NULL AND all_day_date IS NULL""",
                          (ATTENDANT,)).fetchone()[0])
        for field in second_fields:
            totals[field.replace('_seconds','_minutes')]=self._minutes(totals[field])
        # Distinguish invalid source data from response truncation. All counts
        # of valid intervals are exact; unknown invalid allocations are excluded.
        return {'date':day.isoformat(),'start_date':first.isoformat(),'end_date':day.isoformat(),
                'today':today.isoformat(),'period_days':days,'offset_minutes':offset,'days':day_rows,
                'totals':totals,'duration_minutes':duration,'invalid_count':invalid,'truncated':bool(invalid),
                'schedule_complete':not bool(invalid),'completion_through':min(day,today).isoformat(),
                'note':('Выполнено — текущее состояние «выполнено» и сохранённая дата завершения; не история всех смен статуса. '
                    'Будущие дни не являются результатом работы. Известные интервалы — запланированная, не измеренная продолжительность работы; отменённые и удалённые задачи не учитываются. '
                    'Занятость объединяет интервалы, перекрытие — время с двумя и более интервалами; сумма минут расписания может быть выше занятости. '
                    'Оценка относится только к активным делам без начала, но с датой/сроком; задачи без даты не распределены. '
                    'Количество интервалов по дням может включать одну многодневную задачу несколько раз. '
                    'Даты «на весь день» относятся к UTC+10. Внешние календари не подключены.'+
                    (' Есть некорректные интервалы, поэтому известная нагрузка неполна.' if invalid else ''))}

    def _smart_queue(self,c,day,tz,now,offset):
        """Independent local triage. No inferred dependencies or automatic changes.

        Overdue first, then imminent (24 hours), then other actionable work,
        future dated work, and undated tasks. Actual overlapping scheduled
        intervals are a distinct blocked/conflict group, never guessed blockers.
        """
        stamp=_iso(now); owner_today=now.astimezone(_tz(600)).date().isoformat()
        soon=_iso(now+timedelta(hours=24))
        soon_owner=(now+timedelta(hours=24)).astimezone(_tz(600)).date().isoformat()
        selected_begin,selected_end=_day_bounds(day,tz)
        # Scoped metadata only. Compute exact overlaps via SQL EXISTS, using
        # integer Unix seconds so touching appointments never conflict.
        valid="typeof(duration_minutes)='integer' AND duration_minutes BETWEEN 1 AND 10080 AND strftime('%s',start_at) IS NOT NULL"
        active_sql=f'''WITH scoped AS (
            SELECT id,title,due_at,priority,status,created_at,updated_at,completed_at,assigned_by,
                all_day_date,start_at,duration_minutes,
                CASE WHEN start_at IS NOT NULL AND ({valid}) THEN CAST(strftime('%s',start_at) AS INTEGER) END AS start_sec,
                CASE WHEN start_at IS NOT NULL AND ({valid}) THEN CAST(strftime('%s',start_at) AS INTEGER)+duration_minutes*60 END AS end_sec,
                ((due_at IS NOT NULL AND due_at<?) OR (all_day_date IS NOT NULL AND all_day_date<?)) AS late,
                ((due_at IS NOT NULL AND due_at<=?) OR (start_at IS NOT NULL AND start_at<=?)
                    OR (all_day_date IS NOT NULL AND all_day_date<=?)) AS near,
                ((due_at IS NOT NULL AND due_at>=? AND due_at<?) OR all_day_date=?
                    OR (start_at IS NOT NULL AND start_at>=? AND start_at<?)) AS selected_day
            FROM work_tasks WHERE agent=? AND status IN ('open','in_progress')
        ), classified AS (
            SELECT s.*,
                CASE WHEN (s.start_at IS NOT NULL OR s.duration_minutes IS NOT NULL) AND s.start_sec IS NULL THEN 1 ELSE 0 END AS invalid_schedule,
                CASE WHEN s.start_sec IS NOT NULL THEN EXISTS(SELECT 1 FROM scoped peer
                    WHERE peer.id<>s.id AND peer.start_sec<s.end_sec AND peer.end_sec>s.start_sec) ELSE 0 END AS overlap,
                CASE WHEN s.late THEN 0 WHEN s.near THEN 1
                    WHEN s.status='in_progress' THEN 2
                    WHEN s.due_at IS NOT NULL OR s.all_day_date IS NOT NULL OR s.start_at IS NOT NULL THEN 3 ELSE 4 END AS urgency,
                CASE WHEN s.start_at IS NOT NULL AND s.start_at>? THEN 0
                    WHEN s.late OR s.near OR s.status='in_progress' THEN 1 ELSE 0 END AS ready
            FROM scoped s
        ), ranked AS (
            SELECT *,CASE WHEN invalid_schedule OR overlap THEN 'blocked' WHEN urgency=0 THEN 'overdue'
                WHEN urgency=1 THEN 'imminent'
                WHEN urgency=2 THEN 'next' WHEN urgency=3 THEN 'future' ELSE 'unplaced' END AS queue_group,
                CASE WHEN invalid_schedule OR overlap THEN 0 ELSE ready END AS actionable,
                COALESCE(CAST(strftime('%s',due_at) AS INTEGER),
                    CAST(strftime('%s',all_day_date||'T14:00:00+00:00') AS INTEGER),start_sec) AS deadline_key
            FROM classified
        )'''
        params=(stamp,owner_today,soon,soon,soon_owner,_iso(selected_begin),_iso(selected_end),day.isoformat(),
                _iso(selected_begin),_iso(selected_end),ATTENDANT,stamp)
        order="urgency, deadline_key IS NULL,deadline_key,CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END,id"
        # Materialize metadata once in this private connection's temporary DB;
        # repeated group and flat counts do not repeat the expensive overlap scan.
        c.execute('CREATE TEMP TABLE aureiya_queue_snapshot AS '+active_sql+' SELECT * FROM ranked',params)
        count_rows=c.execute('''SELECT queue_group,COUNT(*) AS n,SUM(actionable) AS actionable_count,
            SUM(start_at IS NULL) AS unplaced_count FROM aureiya_queue_snapshot GROUP BY queue_group''').fetchall()
        group_names=('overdue','imminent','next','future','unplaced','blocked')
        counts={key:0 for key in group_names}
        for row in count_rows:counts[row['queue_group']]=row['n']
        total=sum(counts.values());actionable_count=sum(r['actionable_count'] or 0 for r in count_rows)
        unplaced_count=sum(r['unplaced_count'] or 0 for r in count_rows)
        # At most 100 globally ranked task rows plus 20 per category. Separate
        # exact counts survive detail caps, and every category remains visible.
        flat=c.execute(f'SELECT * FROM aureiya_queue_snapshot ORDER BY {order} LIMIT ?',(LIMIT,)).fetchall()
        grouped=c.execute(f'''WITH paged AS (
            SELECT *,ROW_NUMBER() OVER(PARTITION BY queue_group ORDER BY {order}) AS group_rank FROM aureiya_queue_snapshot
        ) SELECT * FROM paged WHERE group_rank<=20 ORDER BY {order}''').fetchall()
        cache={}
        def render(row):
            if row['id'] in cache:return cache[row['id']]
            reasons=[];codes=[];peers=[];peer_count=0
            if row['late']:reasons.append('Срок уже прошёл');codes.append('overdue')
            elif row['near']:
                reasons.append('Дата сегодня или завтра' if row['all_day_date'] else 'Срок или начало в ближайшие 24 часа');codes.append('imminent')
            elif row['urgency']==3:reasons.append('Срок в будущем');codes.append('future_due')
            if row['priority']=='high':reasons.append('Высокий приоритет');codes.append('high_priority')
            if row['status']=='in_progress':reasons.append('Уже в работе');codes.append('in_progress')
            if row['selected_day']:reasons.append('Относится к выбранному дню');codes.append('selected_day')
            if row['invalid_schedule']:
                reasons.append('Неполные данные интервала — проверь расписание');codes.append('invalid_schedule')
            if row['overlap']:
                reasons.append('Пересечение реальных активных интервалов — нужен выбор времени');codes.append('schedule_overlap')
                peer_where=f'''agent=? AND status IN ('open','in_progress') AND id<>? AND start_at IS NOT NULL
                    AND ({valid}) AND CAST(strftime('%s',start_at) AS INTEGER)<?
                    AND CAST(strftime('%s',start_at) AS INTEGER)+duration_minutes*60>?'''
                args=(ATTENDANT,row['id'],row['end_sec'],row['start_sec'])
                peer_count=c.execute(f'SELECT COUNT(*) FROM work_tasks WHERE {peer_where}',args).fetchone()[0]
                peers=[p[0] for p in c.execute(f'SELECT id FROM work_tasks WHERE {peer_where} ORDER BY start_at,id LIMIT 20',args)]
            if row['start_at'] and row['start_at']>stamp:
                reasons.append('Заданное начало ещё не наступило');codes.append('future_start')
            if row['start_at'] is None:
                reasons.append('Без интервала' if row['due_at'] or row['all_day_date'] else 'Без даты и времени');codes.append('unplaced')
            if not reasons:reasons.append('Задача без срочного ограничения');codes.append('next')
            value={**_public_task(row),'all_day_date':row['all_day_date'],'start_at':row['start_at'],
                   'duration_minutes':row['duration_minutes'],'group':row['queue_group'],
                   'urgency':('overdue','imminent','next','future','unplaced')[row['urgency']],
                   'reason':' · '.join(reasons),'reason_codes':codes,'actionable':bool(row['actionable']),
                   'overdue':bool(row['late']),'needs_time':row['start_at'] is None,
                   'conflicts':peers,'conflict_count':peer_count,'conflicts_truncated':len(peers)<peer_count}
            cache[row['id']]=value
            return value
        tasks=[render(row) for row in flat];groups={name:[] for name in group_names}
        for row in grouped:groups[row['queue_group']].append(render(row))
        # Exact first actionable entries, not just those in a truncated global list.
        next_rows=c.execute(f'SELECT * FROM aureiya_queue_snapshot WHERE actionable=1 ORDER BY {order} LIMIT 12').fetchall()
        next_actionable=[render(row) for row in next_rows]
        return {'date':day.isoformat(),'offset_minutes':offset,'as_of':stamp,'imminent_hours':24,
                'tasks':tasks,'groups':groups,'counts':counts,'total':total,
                'actionable_count':actionable_count,'unplaced_count':unplaced_count,'next_actionable':next_actionable,'counts_complete':True,
                'truncated':len(tasks)<total or any(len(groups[k])<counts[k] for k in group_names)
                    or any(v['conflicts_truncated'] for v in cache.values()),
                'note':('Сначала просроченное, затем ближайшие 24 часа и даты сегодня/завтра; значительно более поздний высокий приоритет не перескакивает срочные сроки. '
                    'Будущее заданное начало не означает, что задачу можно выполнить сейчас. '
                    'Пересечения реальных интервалов и некорректные интервалы требуют выбора владельца; иных зависимостей система не предполагает. '
                    'Без интервала — признак необходимости планирования, в том числе у срочных дел. '
                    'Очередь ничего не переносит и не меняет приоритеты. Количества относятся к материализованным задачам; подробности ограничены.')}
