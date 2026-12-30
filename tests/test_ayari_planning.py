from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ayari_planning import Planner, parse_date
from worktools import WorkTools

NOW=datetime(2027,1,1,0,0,tzinfo=timezone.utc)  # 10:00 Vladivostok Friday
DATE='2027-01-02'


def utc(day,clock):
    return datetime.fromisoformat(day+'T'+clock+':00+10:00').astimezone(timezone.utc).isoformat(timespec='seconds')


class DateTests(unittest.TestCase):
    def test_explicit_and_relative_dates(self):
        self.assertEqual(parse_date('сегодня',now=NOW)['date'],'2027-01-01')
        self.assertIsNone(parse_date('завтра',now=NOW)['due_at'])
        self.assertEqual(parse_date('завтра в 15:30',now=NOW)['due_at'],utc(DATE,'15:30'))
        self.assertEqual(parse_date('послезавтра в 9',now=NOW)['time'],'09:00')
        self.assertEqual(parse_date('во вторник в 12 часов 30 минут',now=NOW)['date'],'2027-01-05')
        self.assertEqual(parse_date('в пятницу',now=NOW)['date'],'2027-01-01')
        self.assertEqual(parse_date('15 января 2027',now=NOW)['kind'],'date')
        self.assertEqual(parse_date('02.01.2027 9:15',now=NOW)['due_at'],utc(DATE,'09:15'))
        self.assertEqual(parse_date('2027-01-02T09:30+10:00',now=NOW)['due_at'],utc(DATE,'09:30'))
        self.assertEqual(parse_date('2027-01-02T09:30',now=NOW)['due_at'],utc(DATE,'09:30'))

    def test_reject_ambiguous_invalid_and_past(self):
        for value in ('','сегодня вечером','через пару часов','вчера','2.1','в понедельник или вторник',
                      'сегодня в 9','завтра в 25:00','31.02.2027','2027-99-02','завтра 9','завтра утром 9:00'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                parse_date(value,now=NOW)
        with self.assertRaises(ValueError): parse_date('завтра',offset_minutes=True,now=NOW)


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'data.sqlite3'
        self.tools=WorkTools(self.path); self.plan=Planner(self.path)
        self.patches=[patch('ayari_planning._now',return_value=NOW),patch('worktools._now',return_value=NOW)]
        for p in self.patches:p.start()
        self.addCleanup(lambda: [p.stop() for p in self.patches])

    def tearDown(self): self.tmp.cleanup()

    def add(self,title,**kw): return self.tools.action('attendant','task_add',{'title':title,**kw})
    def update(self,task,**kw): return self.tools.action('attendant','task_update',{'id':task['id'],**kw})
    def call(self,action,**kw): return self.plan.action('attendant',action,{'date':DATE,**kw})

    def test_scope_and_real_conflict_vs_deadline(self):
        a=self.add('Встреча A',start_at=utc(DATE,'10:00'),duration_minutes=60)
        b=self.add('Встреча B',start_at=utc(DATE,'10:30'),duration_minutes=60)
        self.add('Касание',start_at=utc(DATE,'11:30'),duration_minutes=30)
        deadline=self.add('Срок без начала',due_at=utc(DATE,'09:15'))
        all_day=self.add('Весь день',all_day_date=DATE)
        x=self.add('Отменено',start_at=utc(DATE,'09:00'),duration_minutes=60)
        self.update(x,status='cancelled')
        self.tools.action('elder','task_add',{'title':'Личное Сэйры','due_at':utc(DATE,'09:05')})
        result=self.call('plan',start='09:00',end='13:00',duration_minutes=30)
        self.assertEqual(result['interval_count'],3)
        self.assertEqual(result['conflict_count'],1)
        group=result['conflicts'][0]
        self.assertEqual((group['start'],group['end']),('10:30','11:00'))
        self.assertEqual({r['id'] for r in group['tasks']},{a['id'],b['id']})
        self.assertEqual({r['id'] for r in result['unplaced']},{deadline['id'],all_day['id']})
        gaps={(r['start'],r['end']) for r in result['free_windows']}
        self.assertEqual(gaps,{('09:00','10:00'),('12:00','13:00')})
        self.assertEqual(result['slots'][0]['start'],'09:00')
        self.assertEqual([x['task']['id'] for x in result['proposed_schedule']],[all_day['id']])
        self.assertEqual(result['proposed_schedule'][0]['start'],'09:00')
        self.assertEqual([x['task']['id'] for x in result['not_fitted']],[deadline['id']])
        self.assertNotIn('Личное Сэйры',str(result))
        self.assertFalse(result['recurrence_pending'])
        for role in ('empress','elder','younger'):
            with self.assertRaises(ValueError): self.plan.action(role,'plan',{'date':DATE})
        self.assertEqual(self.plan.action('empress','parse',{'text':'завтра'})['date'],DATE)
        # Every planning action leaves original schedule, statuses and dates intact.
        with self.tools.db() as c:
            rows=c.execute('SELECT start_at,due_at,status FROM work_tasks WHERE id IN (?,?,?) ORDER BY id',(a['id'],b['id'],deadline['id'])).fetchall()
        self.assertEqual(rows[0]['start_at'],a['start_at']);self.assertEqual(rows[2]['due_at'],deadline['due_at'])

    def test_multi_day_interval_and_boundary_workload(self):
        self.add('Долгая поездка',start_at=utc('2027-01-01','23:00'),duration_minutes=10080)
        self.add('Срок',due_at=utc(DATE,'11:00'))
        result=self.call('slots')
        self.assertEqual(result['interval_count'],1)
        self.assertFalse(result['truncated'])
        self.assertEqual(result['slots'],[])
        self.assertEqual(result['free_windows'],[])
        week=self.call('workload')
        self.assertEqual(week['days'][0]['scheduled_minutes'],1440)
        self.assertEqual(week['days'][0]['estimated_minutes'],30)
        self.assertEqual(week['days'][0]['active_count'],2)
        self.assertEqual(week['days'][-1]['scheduled_minutes'],1380)

    def test_priority_and_actual_reports(self):
        self.add('Позавчера',all_day_date='2026-12-30')
        high=self.add('Срочное',priority='high',due_at=utc(DATE,'10:00'))
        self.add('Обычное',all_day_date=DATE)
        done=self.add('Действительно завершено',due_at=utc('2027-01-01','10:00'))
        self.update(done,status='done')
        tasks=self.call('priorities')['tasks']
        self.assertEqual(tasks[0]['title'],'Позавчера')
        self.assertEqual(tasks[1]['id'],high['id'])
        evening=self.call('evening',date='2027-01-01')
        self.assertEqual(evening['counts']['completed'],1)
        self.assertIn('Действительно завершено',evening['text'])
        self.assertEqual(self.call('morning',date=DATE)['counts']['completed'],0)

    def _correct(self,title,old,new,field='due'):
        if field=='start': task=self.add(title,start_at=utc(DATE,old),duration_minutes=60)
        else: task=self.add(title,due_at=utc(DATE,old))
        proof=self.call('correction_prepare',task_id=task['id'],field=field)
        if field=='start': updated=self.update(task,start_at=utc(DATE,new),due_at=None)
        else: updated=self.update(task,due_at=utc(DATE,new))
        params={'task_id':task['id'],'token':proof['token'],f'previous_{field}_at':proof['previous_at'],
                f'corrected_{field}_at':updated[field+'_at'],'expected_updated_at':updated['updated_at'],'confirm':True}
        result=self.call('correction',**params)
        return task,result,params

    def test_learning_needs_real_two_sources_and_revoke(self):
        a,r,p=self._correct('Первое','10:00','15:00')
        self.assertFalse(r['preferences']['patterns'][0]['active'])
        self.assertTrue(self.call('correction',**p)['duplicate'])
        self.assertEqual(self.call('preferences')['patterns'][0]['count'],1)
        b,r2,_=self._correct('Второе','11:00','15:00')
        pattern=r2['preferences']['patterns'][0]
        self.assertEqual(pattern['count'],2);self.assertTrue(pattern['active'])
        self.assertEqual(pattern['time'],'15:00')
        slots=self.call('slots',duration_minutes=30)['slots']
        self.assertEqual((slots[0]['start'],slots[0]['end']),('14:30','15:00'))
        self.assertTrue(slots[0]['preference_match'])
        self.call('revoke',id=r['event']['id'])
        self.assertFalse(self.call('preferences')['patterns'][0]['active'])
        self.assertFalse(self.call('slots',duration_minutes=30)['slots'][0]['preference_match'])
        self.tools.action('attendant','task_delete',{'id':b['id']})
        self.assertEqual(self.call('preferences')['patterns'],[])

    def test_start_preferences_and_capture_expiry(self):
        first,r,_=self._correct('Начало один','10:00','13:30',field='start')
        second,r2,_=self._correct('Начало два','11:00','13:30',field='start')
        self.assertTrue(r2['preferences']['patterns'][0]['active'])
        self.assertEqual(r2['preferences']['patterns'][0]['field'],'start')
        # The learned start is booked by the corrected tasks on DATE, so propose
        # it only on a different free date, not over those real intervals.
        self.assertFalse(any(s['preference_match'] for s in self.call('slots')['slots']))
        other=self.call('slots',date='2027-01-03')['slots'][0]
        self.assertEqual(other['start'],'13:30');self.assertTrue(other['preference_match'])
        task=self.add('Просроченная фиксация',due_at=utc(DATE,'08:00'))
        proof=self.call('correction_prepare',task_id=task['id'],field='due')
        updated=self.update(task,due_at=utc(DATE,'09:00'))
        with patch('ayari_planning._now',return_value=datetime(2027,1,1,0,16,tzinfo=timezone.utc)):
            with self.assertRaises(ValueError):
                self.call('correction',task_id=task['id'],token=proof['token'],previous_due_at=proof['previous_at'],
                          corrected_due_at=updated['due_at'],expected_updated_at=updated['updated_at'],confirm=True)

    def test_correction_rejects_forged_stale_and_unconfirmed(self):
        task=self.add('Реальный срок',due_at=utc(DATE,'10:00'))
        proof=self.call('correction_prepare',task_id=task['id'],field='due')
        base={'task_id':task['id'],'token':proof['token'],'previous_due_at':proof['previous_at'],
              'corrected_due_at':utc(DATE,'12:00'),'expected_updated_at':task['updated_at'],'confirm':True}
        with self.assertRaises(ValueError): self.call('correction',**base) # new time not saved
        updated=self.update(task,due_at=utc(DATE,'12:00'))
        base['expected_updated_at']=updated['updated_at']
        for changes in ({'confirm':False},{'token':'0'*32},{'previous_due_at':utc(DATE,'08:00')},{'expected_updated_at':'stale'}):
            with self.assertRaises(ValueError): self.call('correction',**(base|changes))
        self.assertEqual(self.call('preferences')['events'],[])
        result=self.call('correction',**base)
        self.assertTrue(result['event']['valid'])
        self.assertEqual(result['event']['source'],'captured_before_and_saved_after')
        self.update(task,due_at=utc(DATE,'13:00'))
        self.assertFalse(self.call('preferences')['events'][0]['valid'])

    def test_recurrence_preflight_and_pending_no_slots(self):
        row=self.add('Ежедневно',start_at=utc(DATE,'10:00'),duration_minutes=60,repeat='daily')
        distant='2027-03-15'
        result=self.call('slots',date=distant)
        self.assertFalse(result['recurrence_pending'])
        self.assertEqual(result['interval_count'],1)
        repeat=self.call('slots',date=distant)
        self.assertEqual(repeat['generated_occurrences'],0)
        self.assertEqual(repeat['interval_count'],1)
        far=self.call('slots',date='2030-01-01')
        self.assertTrue(far['recurrence_pending'])
        self.assertTrue(far['truncated'])
        self.assertEqual(far['slots'],[])
        with self.tools.db() as c:
            first=c.execute('SELECT start_at,status FROM work_tasks WHERE id=?',(row['id'],)).fetchone()
        self.assertEqual(first['start_at'],row['start_at']);self.assertEqual(first['status'],'open')

if __name__=='__main__': unittest.main()
