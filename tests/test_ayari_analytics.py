"""Real planner aggregates and queue with local WorkTools data."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ayari_planning import Planner
from worktools import WorkTools

NOW=datetime(2027,1,3,2,0,tzinfo=timezone.utc) # 12:00 UTC+10
DAY='2027-01-03'


def utc(day,clock):
    value=datetime.fromisoformat(day+'T'+clock+'+10:00')
    return value.astimezone(timezone.utc).isoformat(timespec='seconds')


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.path=Path(self.tmp.name)/'data.sqlite3'
        self.tools=WorkTools(self.path);self.plan=Planner(self.path)
        self.now=patch('ayari_planning._now',return_value=NOW);self.now.start();self.addCleanup(self.now.stop)
        self.work_now=patch('worktools._now',return_value=NOW);self.work_now.start();self.addCleanup(self.work_now.stop)

    def tearDown(self): self.tmp.cleanup()

    def add(self,title,agent='attendant',**kw): return self.tools.action(agent,'task_add',{'title':title,**kw})
    def update(self,task,agent='attendant',**kw): return self.tools.action(agent,'task_update',{'id':task['id'],**kw})
    def delete(self,task): return self.tools.action('attendant','task_delete',{'id':task['id']})
    def call(self,action,**kw): return self.plan.action('attendant',action,{'date':DAY,**kw})
    def done_at(self,task,when,agent='attendant'):
        with patch('worktools._now',return_value=datetime.fromisoformat(when)):
            return self.update(task,agent,status='done')

    def test_completion_timestamp_date_scope_reopen_trash_and_future(self):
        # Two actual completions on opposite sides of UTC+10 midnight.
        first=self.add('Первое'); self.done_at(first,'2027-01-02T13:59:59+00:00')
        second=self.add('Второе'); self.done_at(second,'2027-01-02T14:00:00+00:00')
        earlier=self.add('До периода'); self.done_at(earlier,'2026-12-20T13:59:00+00:00')
        removed=self.add('Удалено'); self.done_at(removed,'2027-01-02T15:00:00+00:00');self.delete(removed)
        reopened=self.add('Возвращено в работу'); self.done_at(reopened,'2027-01-02T16:00:00+00:00');self.update(reopened,status='open')
        cancelled=self.add('Отменено');self.done_at(cancelled,'2027-01-02T17:00:00+00:00');self.update(cancelled,status='cancelled')
        private=self.add('Личное Сэйры',agent='elder');self.done_at(private,'2027-01-02T18:00:00+00:00','elder')
        future=self.add('Будущая дата в фикстуре');self.done_at(future,'2027-01-03T03:00:00+00:00')
        result=self.call('analytics',days=14)
        self.assertEqual(len(result['days']),14)
        self.assertEqual(result['start_date'],'2026-12-21')
        counts={d['date']:d['completed_count'] for d in result['days']}
        self.assertEqual(counts['2027-01-02'],1);self.assertEqual(counts[DAY],1)
        self.assertEqual(result['totals']['completed_count'],2)
        self.assertEqual(result['totals']['completed_days'],2)
        self.assertEqual(self.call('analytics',days=30)['totals']['completed_count'],3)
        # Same exact UTC timestamps group differently in UTC display.
        utc_result=self.call('analytics',days=14,offset_minutes=0)
        utc_counts={d['date']:d['completed_count'] for d in utc_result['days']}
        self.assertEqual(utc_counts['2027-01-02'],2)
        self.assertEqual(utc_counts[DAY],0)
        future_result=self.call('analytics',date='2027-01-05',days=14)
        self.assertTrue(future_result['days'][-1]['completion_future'])
        self.assertEqual(future_result['days'][-1]['completed_count'],0)
        self.assertEqual(future_result['completion_through'],DAY)
        self.assertEqual(self.tools.action('attendant','task_trash_list',{})['total'],1)
        self.assertFalse(result['recurrence_pending'])

    def test_overlap_union_estimates_and_seconds_across_midnight(self):
        self.add('A',start_at=utc(DAY,'10:00:00'),duration_minutes=60)
        self.add('B',start_at=utc(DAY,'10:30:00'),duration_minutes=60)
        done=self.add('C',start_at=utc(DAY,'10:45:00'),duration_minutes=15);self.update(done,status='done')
        # Half-minute on either side of midnight; exact seconds must sum to 60.
        self.add('Граница',start_at=utc('2027-01-02','23:59:30'),duration_minutes=1)
        self.add('Только срок',due_at=utc(DAY,'15:00:00'))
        self.add('Дата',all_day_date=DAY)
        done_unplaced=self.add('Выполнено без интервала',all_day_date=DAY);self.update(done_unplaced,status='done')
        self.add('Без даты')
        cancelled=self.add('Отменённый интервал',start_at=utc(DAY,'10:00:00'),duration_minutes=180);self.update(cancelled,status='cancelled')
        trashed=self.add('Удалённый интервал',start_at=utc(DAY,'10:00:00'),duration_minutes=180);self.delete(trashed)
        result=self.call('analytics',days=14,duration_minutes=25)
        today=result['days'][-1];previous=result['days'][-2];tot=result['totals']
        self.assertEqual(today['scheduled_count'],4)
        self.assertEqual(today['scheduled_minutes'],135.5)
        self.assertEqual(today['occupied_minutes'],90.5)
        self.assertEqual(today['overlap_minutes'],30)
        self.assertEqual(today['overlap_excess_minutes'],45)
        self.assertEqual(today['conflict_count'],1)
        self.assertEqual(today['unplaced_count'],2)
        self.assertEqual(today['estimated_minutes'],50)
        self.assertEqual(previous['scheduled_seconds'],30)
        self.assertEqual(tot['scheduled_seconds'],8160)
        self.assertEqual(tot['scheduled_minutes'],136)
        self.assertEqual(tot['scheduled_count'],5) # task-days
        self.assertEqual(tot['scheduled_unique_count'],4)
        self.assertEqual(tot['undated_active_count'],1)
        self.assertEqual(tot['completed_count'],2)
        self.assertTrue(result['schedule_complete']);self.assertFalse(result['truncated'])

    def test_smart_queue_urgency_groups_conflict_scope_and_no_mutation(self):
        late=self.add('Просрочено',due_at=utc('2027-01-02','10:00:00'),priority='low')
        imminent=self.add('Скоро',due_at=utc(DAY,'14:00:00'),priority='low')
        far=self.add('Далеко',due_at=utc('2027-02-01','10:00:00'),priority='high')
        tomorrow=self.add('Дата завтра',all_day_date='2027-01-04')
        in_progress=self.add('В работе');self.update(in_progress,status='in_progress')
        undated=self.add('Без даты')
        start_soon=self.add('Начало позже',start_at=utc(DAY,'15:00:00'),duration_minutes=30)
        a=self.add('Перекрытие A',start_at=utc(DAY,'17:00:00'),duration_minutes=60)
        b=self.add('Перекрытие B',start_at=utc(DAY,'17:30:00'),duration_minutes=60)
        touching=self.add('Касание',start_at=utc(DAY,'18:30:00'),duration_minutes=30)
        private=self.add('Личное Мию',agent='younger',due_at=utc(DAY,'13:00:00'))
        cancelled=self.add('Отменено',due_at=utc(DAY,'13:00:00'));self.update(cancelled,status='cancelled')
        done=self.add('Готово');self.update(done,status='done')
        trash=self.add('Удалено',due_at=utc(DAY,'12:30:00'));self.delete(trash)
        with self.tools.db() as c:
            before=[tuple(r) for r in c.execute('SELECT id,due_at,start_at,priority,status FROM work_tasks ORDER BY id')]
        result=self.call('queue')
        ordered=[r['id'] for r in result['tasks']];by_id={r['id']:r for r in result['tasks']}
        self.assertEqual(ordered[0],late['id'])
        self.assertLess(ordered.index(imminent['id']),ordered.index(far['id']))
        self.assertEqual(by_id[late['id']]['group'],'overdue')
        self.assertEqual(by_id[imminent['id']]['group'],'imminent')
        self.assertEqual(by_id[far['id']]['group'],'future')
        self.assertEqual(by_id[tomorrow['id']]['group'],'imminent')
        self.assertEqual(by_id[in_progress['id']]['group'],'next')
        self.assertEqual(by_id[undated['id']]['group'],'unplaced')
        self.assertEqual(by_id[start_soon['id']]['group'],'imminent');self.assertFalse(by_id[start_soon['id']]['actionable'])
        self.assertEqual(by_id[a['id']]['group'],'blocked');self.assertEqual(by_id[a['id']]['conflicts'],[b['id']])
        self.assertEqual(by_id[b['id']]['conflicts'],[a['id']]);self.assertFalse(by_id[b['id']]['actionable'])
        self.assertNotEqual(by_id[touching['id']]['group'],'blocked')
        self.assertEqual(result['counts']['blocked'],2)
        actionable={r['id'] for r in result['next_actionable']}
        self.assertTrue({late['id'],imminent['id'],in_progress['id']}<=actionable)
        self.assertFalse({a['id'],b['id'],far['id'],start_soon['id']} & actionable)
        self.assertFalse({private['id'],cancelled['id'],done['id'],trash['id']} & set(ordered))
        with self.tools.db() as c:
            after=[tuple(r) for r in c.execute('SELECT id,due_at,start_at,priority,status FROM work_tasks ORDER BY id')]
        self.assertEqual(before,after)

    def test_queue_caps_exact_and_validation(self):
        for i in range(110): self.add(f'Задача {i}',due_at=utc(DAY,'14:00:00'))
        result=self.call('queue')
        self.assertEqual(result['total'],110);self.assertEqual(result['counts']['imminent'],110)
        self.assertEqual(result['actionable_count'],110)
        self.assertEqual(len(result['tasks']),100);self.assertEqual(len(result['groups']['imminent']),20)
        self.assertEqual(len(result['next_actionable']),12);self.assertTrue(result['truncated'])
        self.assertTrue(result['counts_complete'])
        for bad in (7,31,True,'14'):
            with self.assertRaises(ValueError):self.call('analytics',days=bad)
        for role in ('empress','elder','younger'):
            with self.assertRaises(ValueError):self.plan.action(role,'analytics',{'date':DAY})
            with self.assertRaises(ValueError):self.plan.action(role,'queue',{'date':DAY})

    def test_pending_repeat_marks_incomplete_without_invented_completions(self):
        self.add('Ежедневно',start_at=utc(DAY,'09:00:00'),duration_minutes=60,repeat='daily')
        result=self.call('analytics',date='2030-01-01',days=14)
        self.assertTrue(result['recurrence_pending'])
        self.assertTrue(result['truncated'])
        self.assertFalse(result['schedule_complete'])
        self.assertTrue(all(d['incomplete'] for d in result['days']))
        self.assertEqual(result['totals']['completed_count'],0)
        queue=self.call('queue',date='2030-01-01')
        self.assertTrue(queue['recurrence_pending']);self.assertFalse(queue['counts_complete'])


if __name__=='__main__':unittest.main()
