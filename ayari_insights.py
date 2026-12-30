"""Local Ayari completion analytics with verified snapshots and honest gaps.

Calendar periods are the owner's fixed UTC+10 calendar. Actual duration is
manually entered; deadline/plan/category at completion come from the verified
snapshot, never inferred retrospectively. Historical overdue workload is only
observed when the app actually samples it; missing days are unknown.
"""
from __future__ import annotations

import calendar
from contextlib import contextmanager, closing
from datetime import date, datetime, time, timedelta, timezone
import re
import sqlite3

from ayari_tasks import CATEGORIES, _occurrence_date

ATTENDANT='attendant'
SUPERVISORS=('empress','elder','younger')
LOCAL=timezone(timedelta(hours=10))
GROUPS=('personal','work','family')
SCOPES=('all',*GROUPS,'unknown')
MONTHS=('Январь','Февраль','Март','Апрель','Май','Июнь','Июль','Август','Сентябрь','Октябрь','Ноябрь','Декабрь')
CATEGORY_LABELS={'none':'Без категории','personal':'Личное','work':'Работа','home':'Дом','shopping':'Покупки',
                 'health':'Здоровье','study':'Обучение','other':'Другое','unknown':'Историческая категория неизвестна'}
GROUP_LABELS={'personal':'Личное','work':'Работа','family':'Семья','unknown':'Исторический календарь неизвестен'}


def _now(): return datetime.now(timezone.utc)


def _iso(value): return value.astimezone(timezone.utc).isoformat(timespec='seconds')


def _parse_stamp(value):
    if not isinstance(value,str) or not value or len(value)>40:
        return None
    try:
        dt=datetime.fromisoformat(value.replace('Z','+00:00'))
        if dt.tzinfo is None or dt.utcoffset() is None:return None
        return dt.astimezone(timezone.utc)
    except (ValueError,TypeError,OverflowError):return None


def _date(value,default=None):
    if value is None or value=='':return default
    if not isinstance(value,str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}',value):
        raise ValueError('Дата: ГГГГ-ММ-ДД')
    try:
        result=date.fromisoformat(value)
        if not 1900<=result.year<=2200:raise ValueError()
        return result
    except (ValueError,OverflowError):raise ValueError('Некорректная дата') from None


def _bounds(day,period):
    if period=='week':
        first=day-timedelta(days=day.weekday());last=first+timedelta(days=6)
    elif period=='month':
        first=day.replace(day=1);last=day.replace(day=calendar.monthrange(day.year,day.month)[1])
    elif period=='year':
        first=date(day.year,1,1);last=date(day.year,12,31)
    else: raise ValueError('Период: week, month или year')
    return first,last


def _range_iso(first,last):
    return _iso(datetime.combine(first,time.min,LOCAL)),_iso(datetime.combine(last+timedelta(days=1),time.min,LOCAL))


def _day_iter(first,last):
    for i in range((last-first).days+1):yield first+timedelta(days=i)


def _pct(num,den):return round(num*100/den,1) if den else None


def _zero():
    return {key:0 for key in ('completed_count','verified_count','actual_known_count','planned_known_count',
            'paired_count','on_time_count','late_count','_actual_sum','_planned_sum','_paired_actual_sum','_paired_planned_sum')}


def _finish(acc):
    out={k:v for k,v in acc.items() if not k.startswith('_')}
    complete=out['completed_count']; actual=out['actual_known_count']; planned=out['planned_known_count'];pair=out['paired_count']
    denom=out['on_time_count']+out['late_count']
    out.update(legacy_unknown_count=complete-out['verified_count'],actual_unknown_count=complete-actual,
               planned_unknown_count=complete-planned,actual_minutes=acc['_actual_sum'] if actual else None,
               planned_minutes=acc['_planned_sum'] if planned else None,
               paired_actual_minutes=acc['_paired_actual_sum'] if pair else None,
               paired_planned_minutes=acc['_paired_planned_sum'] if pair else None,
               paired_delta_minutes=acc['_paired_actual_sum']-acc['_paired_planned_sum'] if pair else None,
               on_time_unknown_count=complete-denom,on_time_evaluable_count=denom,on_time_pct=_pct(out['on_time_count'],denom),
               actual_coverage_pct=_pct(actual,complete),planned_coverage_pct=_pct(planned,complete),
               paired_coverage_pct=_pct(pair,complete),on_time_coverage_pct=_pct(denom,complete))
    return out


def _evidence(row):
    completed=_parse_stamp(row['completed_at']); recorded=_parse_stamp(row['completion_recorded_at'])
    # The migration doesn't manufacture historical snapshots: only actual new
    # transitions have completion_verified and a matching recording timestamp.
    verified=bool(row['completion_verified']==1 and completed is not None and recorded==completed)
    category=row['completed_category'] if verified and row['completed_category'] in CATEGORIES else 'unknown'
    group=row['completed_calendar_group'] if verified and row['completed_calendar_group'] in GROUPS else 'unknown'
    actual=row['actual_minutes']
    if type(actual) is not int or not 0<=actual<=10080:actual=None
    plan=None;on_time=None
    if verified:
        scheduled_start=_parse_stamp(row['completed_start_at']);due=_parse_stamp(row['completed_due_at'])
        planned=row['completed_planned_minutes']
        # A known planned duration requires the original real scheduled interval,
        # not a deadline-only task or current mutable schedule.
        if (type(planned) is int and 1<=planned<=10080 and scheduled_start is not None
                and due is not None and scheduled_start+timedelta(minutes=planned)==due
                and not row['completed_all_day_date']):
            plan=planned
        if due is not None and not row['completed_all_day_date']:
            on_time=completed<=due
        elif not row['completed_due_at'] and row['completed_all_day_date']:
            try:
                deadline=_date(row['completed_all_day_date'])
                on_time=completed.astimezone(LOCAL).date()<=deadline
            except ValueError:pass
    return {'verified':verified,'category':category,'calendar_group':group,'actual':actual,'planned':plan,'on_time':on_time}


def _add(acc,evidence):
    acc['completed_count']+=1
    if evidence['verified']:acc['verified_count']+=1
    actual=evidence['actual'];planned=evidence['planned'];on_time=evidence['on_time']
    if actual is not None:acc['actual_known_count']+=1;acc['_actual_sum']+=actual
    if planned is not None:acc['planned_known_count']+=1;acc['_planned_sum']+=planned
    if actual is not None and planned is not None:
        acc['paired_count']+=1;acc['_paired_actual_sum']+=actual;acc['_paired_planned_sum']+=planned
    if on_time is True:acc['on_time_count']+=1
    elif on_time is False:acc['late_count']+=1


class Insights:
    def __init__(self,path):
        self.path=str(path)
        with self.db() as c:
            c.executescript('''
                CREATE TABLE IF NOT EXISTS aureiya_overdue_observations(
                    day TEXT NOT NULL,calendar_group TEXT NOT NULL,observed_at TEXT NOT NULL,
                    open_count INTEGER NOT NULL,overdue_count INTEGER NOT NULL,complete INTEGER NOT NULL,
                    PRIMARY KEY(day,calendar_group)
                );
                CREATE INDEX IF NOT EXISTS aureiya_overdue_scope ON aureiya_overdue_observations(calendar_group,day);
                CREATE INDEX IF NOT EXISTS aureiya_insights_completion_idx ON work_tasks(agent,status,completed_at);
                CREATE INDEX IF NOT EXISTS aureiya_insights_assignment_idx ON work_tasks(agent,assigned_at,assigned_by);
            ''')

    @contextmanager
    def db(self):
        with closing(sqlite3.connect(self.path,timeout=8)) as c:
            c.row_factory=sqlite3.Row
            with c:yield c

    @staticmethod
    def _access(agent):
        if not isinstance(agent,str) or agent!=ATTENDANT:
            raise ValueError('Личная аналитика доступна только Аяри')

    @staticmethod
    def _pending_recurrence(c,today):
        # Do not silently expand schedules while a view is sampled. If an
        # already-confirmed series hasn't materialized up through this owner
        # date, observed counts are explicitly incomplete, not full totals.
        for row in c.execute('''SELECT anchor_date,frequency,next_index,until_date FROM work_task_series
            WHERE active=1 AND exhausted=0'''):
            try:
                next_day=_occurrence_date(date.fromisoformat(row['anchor_date']),row['frequency'],row['next_index'])
                if next_day.year>2200 or row['until_date'] and next_day.isoformat()>row['until_date']:continue
                if next_day<=today:return True
            except (ValueError,TypeError,OverflowError,KeyError):return True
        return False

    @staticmethod
    def _observation(row):
        return {'date':row['day'],'calendar_group':row['calendar_group'],'observed_at':row['observed_at'],
                'open_count':row['open_count'],'overdue_count':row['overdue_count'],'complete':bool(row['complete'])}

    def observe_overdue(self,agent=ATTENDANT):
        """Capture current UTC+10 day only, using actual currently stored tasks.

        Safe to call after a view or task mutation. Same-value polling doesn't
        rewrite rows more than every five minutes; changed totals are stored
        immediately. No caller-supplied historical dates or generated history.
        """
        self._access(agent);now=_now();stamp=_iso(now);today=now.astimezone(LOCAL).date();day=today.isoformat()
        refresh_before=_iso(now-timedelta(minutes=5))
        counts={key:[0,0] for key in ('all',*GROUPS)}
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            for row in c.execute('''SELECT calendar_group,COUNT(*) AS n,
                COALESCE(SUM((all_day_date IS NOT NULL AND all_day_date<?) OR
                             (all_day_date IS NULL AND due_at IS NOT NULL AND due_at<?)),0) AS late
                FROM work_tasks WHERE agent=? AND status IN ('open','in_progress') GROUP BY calendar_group''',
                (day,stamp,ATTENDANT)):
                counts['all'][0]+=row['n'];counts['all'][1]+=row['late']
                if row['calendar_group'] in GROUPS:counts[row['calendar_group']]=[row['n'],row['late']]
            complete=not self._pending_recurrence(c,today)
            for scope,(n,late) in counts.items():
                c.execute('''INSERT INTO aureiya_overdue_observations(day,calendar_group,observed_at,open_count,overdue_count,complete)
                    VALUES(?,?,?,?,?,?) ON CONFLICT(day,calendar_group) DO UPDATE SET
                    observed_at=excluded.observed_at,open_count=excluded.open_count,overdue_count=excluded.overdue_count,complete=excluded.complete
                    WHERE excluded.observed_at>=aureiya_overdue_observations.observed_at AND (
                        excluded.open_count<>aureiya_overdue_observations.open_count OR
                        excluded.overdue_count<>aureiya_overdue_observations.overdue_count OR
                        excluded.complete<>aureiya_overdue_observations.complete OR aureiya_overdue_observations.observed_at<=?)''',
                    (day,scope,stamp,n,late,int(complete),refresh_before))
            row=c.execute('SELECT * FROM aureiya_overdue_observations WHERE day=? AND calendar_group=\'all\'',(day,)).fetchone()
            return self._observation(row)

    def action(self,agent,action,data):
        self._access(agent)
        if not isinstance(data,dict):raise ValueError('Ожидаются параметры отчёта')
        if action=='observe_overdue':
            if set(data)-{'action'}:raise ValueError('Наблюдение доступно только на текущий день')
            return self.observe_overdue(agent)
        if action not in ('report','analytics','week','month','year','year_report'):
            raise ValueError('Неизвестный отчёт')
        period=('year' if action=='year_report' else action) if action in ('week','month','year','year_report') else data.get('period','month')
        if period not in ('week','month','year'):raise ValueError('Период: week, month или year')
        offset=data.get('offset_minutes',600)
        if type(offset) is not int or offset!=600:raise ValueError('Отчёт использует календарь UTC+10')
        scope=data.get('calendar_group','all')
        if not isinstance(scope,str) or scope not in SCOPES:raise ValueError('Неизвестный календарь отчёта')
        now=_now();day=_date(data.get('date'),now.astimezone(LOCAL).date());first,last=_bounds(day,period)
        # Every explicit report request can contribute a real *current* sample;
        # selecting a past report never writes an invented past observation.
        self.observe_overdue(agent)
        with self.db() as c:
            c.execute('BEGIN')
            return self._report(c,period,day,first,last,scope,now)

    def _report(self,c,period,day,first,last,scope,now):
        begin,end=_range_iso(first,last);stamp=_iso(now)
        dates=list(_day_iter(first,last));today=now.astimezone(LOCAL).date()
        def key_for(d):return d.strftime('%Y-%m') if period=='year' else d.isoformat()
        acc={key_for(d):_zero() for d in dates};total=_zero()
        categories={key:_zero() for key in (*CATEGORIES,'unknown')}
        group_totals={key:_zero() for key in (*GROUPS,'unknown')}
        supervisor_done={a:0 for a in SUPERVISORS}
        # Only scalar evidence, not task titles/notes. Actual completion report
        # reads currently-live done rows and excludes trashed, cancelled, reopened.
        rows=c.execute('''SELECT completed_at,completion_recorded_at,completion_verified,actual_minutes,
            completed_due_at,completed_all_day_date,completed_start_at,completed_planned_minutes,
            completed_category,completed_calendar_group,assigned_by FROM work_tasks
            WHERE agent=? AND status='done' AND completed_at>=? AND completed_at<? AND completed_at<=?''',
            (ATTENDANT,begin,end,stamp))
        for row in rows:
            completed=_parse_stamp(row['completed_at'])
            if completed is None or completed>now:continue
            completed_day=completed.astimezone(LOCAL).date()
            if not first<=completed_day<=last:continue
            evidence=_evidence(row);group=evidence['calendar_group']
            _add(group_totals[group],evidence)
            if scope!='all' and group!=scope:continue
            _add(total,evidence);_add(acc[key_for(completed_day)],evidence);_add(categories[evidence['category']],evidence)
            if row['assigned_by'] in SUPERVISORS:supervisor_done[row['assigned_by']]+=1
        # Each currently preserved recurring series counts once as an assignment,
        # not once for every auto-materialized occurrence. Group filter here is
        # current task calendar, not a retrospectively inferred assignment scope.
        supervisor_assigned={a:0 for a in SUPERVISORS}
        if scope!='unknown':
            extra=' AND calendar_group=?' if scope!='all' else ''
            params=(ATTENDANT,begin,end,stamp,*([scope] if extra else []))
            for r in c.execute('''SELECT assigned_by,COUNT(DISTINCT CASE WHEN series_id IS NOT NULL
                THEN 'series:'||series_id ELSE 'task:'||id END) AS n FROM work_tasks
                WHERE agent=? AND assigned_by IN ('empress','elder','younger') AND assigned_at>=? AND assigned_at<? AND assigned_at<=?'''+extra+' GROUP BY assigned_by',params):
                supervisor_assigned[r['assigned_by']]=r['n']
        supervisors=[{'agent':a,'assigned_count':supervisor_assigned[a],'completed_count':supervisor_done[a]} for a in SUPERVISORS]
        observed={r['day']:self._observation(r) for r in c.execute('''SELECT * FROM aureiya_overdue_observations
            WHERE calendar_group=? AND day>=? AND day<=? AND day<=? ORDER BY day''',
            (scope,first.isoformat(),last.isoformat(),today.isoformat()))}
        overdue=[observed.get(d.isoformat(),{'date':d.isoformat(),'calendar_group':scope,'observed_at':None,
                    'open_count':None,'overdue_count':None,'complete':None}) for d in dates]
        buckets=[]
        for key in acc:
            if period=='year':
                y,m=map(int,key.split('-'));bfirst=date(y,m,1);blast=date(y,m,calendar.monthrange(y,m)[1]);label=MONTHS[m-1]
            else:bfirst=date.fromisoformat(key);blast=bfirst;label=bfirst.strftime('%d.%m')
            samples=[o for o in overdue if bfirst.isoformat()<=o['date']<=blast.isoformat() and o['observed_at'] is not None]
            good=[o for o in samples if o['complete']]
            buckets.append({'key':key,'date':bfirst.isoformat(),'label':label,'start_date':bfirst.isoformat(),'end_date':blast.isoformat(),
                            'future':bfirst>today,**_finish(acc[key]),'overdue_observed_days':len(samples),
                            'overdue_complete_days':len(good),'overdue_last_count':good[-1]['overdue_count'] if good else None,
                            'overdue_last_observed_at':good[-1]['observed_at'] if good else None,
                            'overdue_peak':max(o['overdue_count'] for o in good) if good else None})
        finished=_finish(total)
        category_rows=[{'category':key,'label':CATEGORY_LABELS.get(key,key),**_finish(value)} for key,value in categories.items() if value['completed_count']]
        calendar_groups=[{'calendar_group':key,'label':GROUP_LABELS[key],**_finish(value)} for key,value in group_totals.items()]
        observed_days=sum(o['observed_at'] is not None for o in overdue)
        complete_days=sum(o['complete'] is True for o in overdue)
        return {'period':period,'calendar_group':scope,'date':day.isoformat(),'start_date':first.isoformat(),
                'end_date':last.isoformat(),'today':today.isoformat(),'offset_minutes':600,'buckets':buckets,'totals':finished,
                'categories':category_rows,'calendar_groups':calendar_groups,'supervisors':supervisors,
                'supervisors_scope':'current_calendar_for_assignment_and_completion_snapshot_for_completion',
                'overdue':overdue,'overdue_observed_days':observed_days,'overdue_complete_days':complete_days,
                'recommendations':self._recommendations(finished,overdue,today),
                'note':('Отчёт UTC+10 по текущим завершённым задачам и фактической дате сохранённого завершения. '
                    'План, срок и категория берутся из подтверждённого снимка на момент завершения; у старых записей без снимка эти значения неизвестны. '
                    'Фактические минуты введены вручную; отсутствие значения не равно нулю. Сравнение плана и факта только на одних и тех же задачах. '
                    'Процент выполнения в срок учитывает только известный срок перед завершением. Задачи на весь день оцениваются по дате UTC+10. '
                    'Просрочки — отдельные наблюдения сохранённых заданий; между днями без наблюдения нет данных, не ноль. '
                    'Поручение или серия повторений считается один раз по дате назначения, а завершение — по каждому сохранённому выполненному экземпляру. '
                    'При фильтре назначение учитывает текущий календарь, завершение — снимок календаря. Удалённые/отменённые завершения не учитываются.')}

    @staticmethod
    def _recommendations(totals,overdue,today):
        rec=[]
        def add(code,text,evidence):rec.append({'code':code,'text':text,'evidence':evidence})
        missing=totals['actual_unknown_count']
        if missing:
            add('enter_actual',f'Внеси фактическое время для {missing} завершённых задач, если оно известно.',
                {'actual_unknown_count':missing,'completed_count':totals['completed_count']})
        if totals['late_count']:
            add('review_late',f'Разбери {totals["late_count"]} завершений позже подтверждённого срока: проверь будущие сроки и план.',
                {'late_count':totals['late_count'],'on_time_evaluable_count':totals['on_time_evaluable_count']})
        if totals['on_time_unknown_count']:
            add('set_deadline',f'Для {totals["on_time_unknown_count"]} завершений срок перед завершением неизвестен; указывай точные сроки до завершения, если они важны.',
                {'on_time_unknown_count':totals['on_time_unknown_count'],'completed_count':totals['completed_count']})
        delta=totals['paired_delta_minutes']
        if delta is not None and delta>0:
            add('review_duration',f'На {totals["paired_count"]} сопоставимых задачах факт больше плана на {delta} мин. Уточни будущие оценки длительности.',
                {'paired_count':totals['paired_count'],'paired_planned_minutes':totals['paired_planned_minutes'],
                 'paired_actual_minutes':totals['paired_actual_minutes'],'delta_minutes':delta})
        samples=[o for o in overdue if o['complete'] and o['observed_at'] is not None]
        if samples and samples[-1]['overdue_count']:
            latest=samples[-1]
            text=(f'На последнем наблюдении сегодня было {latest["overdue_count"]} просроченных дел; проверь очередь.' if latest['date']==today.isoformat()
                  else f'На последнем наблюдении {latest["date"]} было {latest["overdue_count"]} просроченных дел; это исторический снимок, проверь текущую очередь отдельно.')
            add('review_overdue',text,{'date':latest['date'],'observed_at':latest['observed_at'],'overdue_count':latest['overdue_count']})
        if len(samples)>=2 and samples[-1]['overdue_count']>samples[-2]['overdue_count']:
            older,newer=samples[-2:];delta=newer['overdue_count']-older['overdue_count']
            add('compare_observations',f'Между двумя последними наблюдениями ({older["date"]} и {newer["date"]}) просроченных дел стало на {delta} больше; сверь причины.',
                {'from_date':older['date'],'to_date':newer['date'],'from_count':older['overdue_count'],'to_count':newer['overdue_count']})
        return rec
