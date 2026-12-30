"""Local verified completion, actual durations and observed overdue reports."""
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from ayari_insights import Insights
from worktools import WorkTools

NOW=datetime(2027,1,6,2,tzinfo=timezone.utc) # UTC+10 12:00
DAY='2027-01-06'


def utc(day,clock):
    return datetime.fromisoformat(day+'T'+clock+'+10:00').astimezone(timezone.utc).isoformat(timespec='seconds')


class InsightTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.path=Path(self.tmp.name)/'data.sqlite3'
        self.work=WorkTools(self.path);self.insights=Insights(self.path)
        self.work_clock=patch('worktools._now',return_value=NOW);self.work_clock.start();self.addCleanup(self.work_clock.stop)
        self.clock=patch('ayari_insights._now',return_value=NOW);self.clock.start();self.addCleanup(self.clock.stop)

    def tearDown(self):self.tmp.cleanup()

    def add(self,title,**kw):return self.work.action('attendant','task_add',{'title':title,**kw})
    def update(self,task,**kw):return self.work.action('attendant','task_update',{'id':task['id'],**kw})
    def done(self,task,at,**kw):
        with patch('worktools._now',return_value=datetime.fromisoformat(at)):
            return self.update(task,status='done',**kw)
    def report(self,period='month',**kw):return self.insights.action('attendant','report',{'date':DAY,'period':period,**kw})

    def test_verified_actual_plan_deadline_snapshot_zero_and_legacy(self):
        # Two comparable timed tasks, one actual zero minutes is a known value.
        a=self.add('A',start_at=utc('2027-01-05','10:00:00'),duration_minutes=60,category='work',calendar_group='work')
        self.done(a,utc('2027-01-05','10:50:00'),actual_minutes=70)
        # Later edits must not rewrite plan, deadline, category or calendar snapshot.
        self.update(a,start_at=utc('2027-01-04','08:00:00'),duration_minutes=10,due_at=None,
                    category='health',calendar_group='personal',actual_minutes=75)
        b=self.add('B',start_at=utc('2027-01-05','12:00:00'),duration_minutes=30,category='home',calendar_group='family')
        self.done(b,utc('2027-01-05','13:00:00'),actual_minutes=0)
        c=self.add('Только срок',due_at=utc('2027-01-05','17:00:00'),category='study')
        self.done(c,utc('2027-01-05','16:00:00'))
        d=self.add('Без срока',category='work',calendar_group='work');self.done(d,utc('2027-01-05','18:00:00'),actual_minutes=10)
        e=self.add('На весь день',all_day_date='2027-01-05',category='home',calendar_group='family')
        self.done(e,utc('2027-01-05','23:59:59'))
        legacy=self.add('Старое',due_at=utc('2027-01-05','20:00:00'),category='health');self.done(legacy,utc('2027-01-05','19:00:00'))
        # Mimic a pre-upgrade completed row; it had no verified snapshot.
        with self.work.db() as conn:
            conn.execute('''UPDATE work_tasks SET completion_verified=0,completion_recorded_at=NULL,
             completed_due_at=NULL,completed_start_at=NULL,completed_all_day_date=NULL,
             completed_planned_minutes=NULL,completed_category=NULL,completed_calendar_group=NULL WHERE id=?''',(legacy['id'],))
        self.update(legacy,actual_minutes=20)
        result=self.report();tot=result['totals']
        self.assertEqual(tot['completed_count'],6);self.assertEqual(tot['verified_count'],5)
        self.assertEqual(tot['actual_known_count'],4);self.assertEqual(tot['actual_unknown_count'],2)
        self.assertEqual(tot['actual_minutes'],105)
        self.assertEqual(tot['planned_known_count'],2);self.assertEqual(tot['planned_minutes'],90)
        self.assertEqual(tot['paired_count'],2);self.assertEqual(tot['paired_actual_minutes'],75)
        self.assertEqual(tot['paired_planned_minutes'],90);self.assertEqual(tot['paired_delta_minutes'],-15)
        self.assertEqual(tot['on_time_count'],3);self.assertEqual(tot['late_count'],1)
        self.assertEqual(tot['on_time_unknown_count'],2);self.assertEqual(tot['on_time_evaluable_count'],4)
        self.assertEqual(tot['on_time_pct'],75.0)
        self.assertEqual(tot['actual_coverage_pct'],66.7)
        cat={r['category']:r for r in result['categories']}
        self.assertEqual(cat['work']['actual_minutes'],85)
        self.assertNotIn('health',cat) # later edits and legacy categories are not inferred
        self.assertEqual(cat['unknown']['actual_minutes'],20)
        self.assertEqual(self.report(calendar_group='work')['totals']['completed_count'],2)
        self.assertEqual(self.report(calendar_group='family')['totals']['completed_count'],2)
        self.assertEqual(self.report(calendar_group='unknown')['totals']['completed_count'],1)
        self.assertEqual(sum(r['completed_count'] for r in result['buckets']),6)
        self.assertEqual({r['code'] for r in result['recommendations']} >= {'enter_actual','review_late','set_deadline'},True)

    def test_empty_unknown_and_timezone_periods(self):
        result=self.report('week')
        self.assertEqual((result['start_date'],result['end_date']),('2027-01-04','2027-01-10'))
        self.assertEqual(len(result['buckets']),7)
        for k in ('actual_minutes','planned_minutes','paired_planned_minutes','on_time_pct','actual_coverage_pct'):
            self.assertIsNone(result['totals'][k])
        self.assertEqual(result['recommendations'],[])
        self.assertEqual(self.report('month',date='2028-02-02')['end_date'],'2028-02-29')
        year=self.report('year');self.assertEqual(len(year['buckets']),12)
        self.assertEqual(year['buckets'][-1]['end_date'],'2027-12-31')
        for role in ('empress','elder','younger'):
            with self.assertRaises(ValueError):self.insights.action(role,'report',{})
            with self.assertRaises(ValueError):self.insights.observe_overdue(role)
        for kw in ({'offset_minutes':0},{'calendar_group':'bogus'},{'date':'wrong'},{'period':'wrong'}):
            with self.assertRaises(ValueError):self.insights.action('attendant','report',kw)
        with self.assertRaises(ValueError):self.insights.action('attendant','observe_overdue',{'date':'2020-01-01'})

    def test_month_year_actual_completion_boundary_and_trash_scope(self):
        # UTC midnight isn't the owner's date boundary; 14:00 UTC is.
        a=self.add('Январь');self.done(a,'2027-01-31T13:59:59+00:00',actual_minutes=10)
        b=self.add('Февраль');self.done(b,'2027-01-31T14:00:00+00:00',actual_minutes=20)
        gone=self.add('Удалено');self.done(gone,'2027-02-01T01:00:00+00:00',actual_minutes=500)
        self.work.action('attendant','task_delete',{'id':gone['id']})
        reopened=self.add('Продолжается');self.done(reopened,'2027-02-01T01:00:00+00:00',actual_minutes=500);self.update(reopened,status='open')
        cancelled=self.add('Отменено');self.done(cancelled,'2027-02-01T01:00:00+00:00',actual_minutes=500);self.update(cancelled,status='cancelled')
        private=self.work.action('elder','task_add',{'title':'Сэйра'})
        with patch('worktools._now',return_value=datetime(2027,2,1,1,tzinfo=timezone.utc)):
            self.work.action('elder','task_update',{'id':private['id'],'status':'done'})
        with patch('ayari_insights._now',return_value=datetime(2027,2,2,1,tzinfo=timezone.utc)):
            result=self.report('year',date='2027-02-01')
            self.assertEqual(result['buckets'][0]['completed_count'],1)
            self.assertEqual(result['buckets'][0]['actual_minutes'],10)
            self.assertEqual(result['buckets'][1]['completed_count'],1)
            self.assertEqual(result['buckets'][1]['actual_minutes'],20)
            self.assertEqual(result['totals']['completed_count'],2)
            self.assertEqual(result['totals']['actual_minutes'],30)
            self.work.action('attendant','task_trash_restore',{'id':gone['id']})
            self.assertEqual(self.report('year',date='2027-02-01')['totals']['actual_minutes'],530)

    def test_overdue_observations_only_real_days_and_latest(self):
        a=self.add('Первое',all_day_date='2027-01-02',calendar_group='work')
        with patch('ayari_insights._now',return_value=datetime(2027,1,3,2,tzinfo=timezone.utc)):
            first=self.insights.observe_overdue()
        self.assertEqual(first['overdue_count'],1)
        b=self.add('Второе',due_at=utc('2027-01-04','10:00:00'),calendar_group='family')
        with patch('ayari_insights._now',return_value=datetime(2027,1,5,2,tzinfo=timezone.utc)):
            newer=self.insights.observe_overdue()
        self.assertEqual(newer['overdue_count'],2)
        result=self.report();observed={r['date']:r for r in result['overdue']}
        self.assertEqual(observed['2027-01-03']['overdue_count'],1)
        self.assertIsNone(observed['2027-01-04']['overdue_count'])
        self.assertEqual(observed['2027-01-05']['overdue_count'],2)
        self.assertEqual(observed['2027-01-06']['overdue_count'],2)
        self.assertEqual(self.report(calendar_group='work')['overdue'][-1]['calendar_group'],'work')
        work={r['date']:r for r in self.report(calendar_group='work')['overdue']}
        self.assertEqual(work[DAY]['overdue_count'],1)
        self.update(a,status='done')
        latest=self.insights.observe_overdue()
        self.assertEqual(latest['overdue_count'],1) # immediate same-day changed sample
        prev=self.report('month',date='2026-12-01')
        self.assertTrue(all(r['observed_at'] is None for r in prev['overdue']))
        with self.work.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM aureiya_overdue_observations WHERE calendar_group='all'").fetchone()[0],3)

    def test_supervisor_series_count_and_completion_count(self):
        recurring=self.work.action('empress','task_assign',{'title':'Повтор','all_day_date':'2027-01-06','repeat':'daily','calendar_group':'work'})
        other=self.work.action('elder','task_assign',{'title':'Разовое','calendar_group':'family'})
        self.done(recurring,utc(DAY,'11:00:00'))
        self.done(other,utc(DAY,'11:30:00'))
        self.work.action('younger','task_assign',{'title':'Открыто'})
        rows={r['agent']:r for r in self.report()['supervisors']}
        self.assertEqual(rows['empress']['assigned_count'],1)
        self.assertEqual(rows['empress']['completed_count'],1)
        self.assertEqual(rows['elder']['assigned_count'],1)
        self.assertEqual(rows['elder']['completed_count'],1)
        self.assertEqual(rows['younger']['assigned_count'],1)
        self.assertEqual(rows['younger']['completed_count'],0)
        selected={r['agent']:r for r in self.report(calendar_group='work')['supervisors']}
        self.assertEqual(selected['empress']['assigned_count'],1)
        self.assertEqual(selected['elder']['assigned_count'],0)
        self.assertEqual(selected['elder']['completed_count'],0)

    def test_stale_recurrence_sample_marked_incomplete(self):
        self.add('Повтор',all_day_date=DAY,repeat='daily')
        with patch('ayari_insights._now',return_value=datetime(2028,1,1,2,tzinfo=timezone.utc)):
            sample=self.insights.observe_overdue()
            self.assertFalse(sample['complete'])
            report=self.report(date='2028-01-01')
            self.assertEqual(report['overdue_observed_days'],1)
            self.assertEqual(report['overdue_complete_days'],0)
            self.assertEqual(report['totals']['completed_count'],0)

if __name__=='__main__':unittest.main()
