"""Fourth-role isolation and compatibility with earlier on-disk memory."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from memory import Memory


class AttendantMemoryTests(unittest.TestCase):
    roles = ('empress','elder','younger','attendant')

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'data.sqlite3'

    def tearDown(self):
        self.tmp.cleanup()

    def test_isolation_for_four_cores(self):
        m=Memory(self.path)
        private={a:m.add(a,{'kind':'preference','title':'личное '+a,'text':'секрет-'+a}) for a in self.roles}
        for a in self.roles:
            self.assertEqual(m.summary(a)['counts']['all'],1)
            self.assertEqual(m.browse(a,{})['items'][0]['id'],private[a]['id'])
            self.assertEqual(m.detail(a,{'type':'record','id':private[a]['id']})['text'],'секрет-'+a)
            self.assertEqual(m.state(a)['shared'],[])
            for b in self.roles:
                if a!=b:
                    self.assertEqual(m.browse(a,{'query':b})['total'],0)
                    self.assertEqual(m.search(a,b)['matches'],[])
                    with self.assertRaises(ValueError):
                        m.detail(a,{'type':'record','id':private[b]['id']})
                    with self.assertRaises(ValueError):
                        m.revoke(a,{'kind':'record','id':private[b]['id']})

    def test_share_three_recipients_then_narrow_and_revoke(self):
        m=Memory(self.path)
        src=m.record_result('attendant','actual-r1','Личный вопрос','Личный ответ')
        lesson=m.review('attendant',{'source_id':src['id'],'method':'Рабочий метод','outcome':'helped','rating':5})
        all_other=['empress','elder','younger']
        shared=m.share('attendant',{'id':lesson['id'],'recipients':all_other})
        self.assertEqual(shared['recipients'],sorted(all_other))
        for a in all_other:
            rows=m.browse(a,{'category':'shared'})['items']
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]['id'],lesson['id'])
            detail=m.detail(a,{'type':'lesson','id':lesson['id']})
            self.assertTrue(detail['shared'])
            self.assertEqual(detail['method'],'Рабочий метод')
            self.assertNotIn('source_id',detail)
            self.assertNotIn('recipients',detail)
            self.assertNotIn('Личный ответ',json.dumps(detail,ensure_ascii=False))
            self.assertEqual(m.browse(a,{'query':'Личный ответ'})['total'],0)
            with self.assertRaises(ValueError): m.detail(a,{'type':'record','id':src['id']})
        with self.assertRaises(ValueError): m.share('attendant',{'id':lesson['id'],'recipients':[*all_other,'attendant']})
        with self.assertRaises(ValueError): m.share('attendant',{'id':lesson['id'],'recipients':['attendant']})
        with self.assertRaises(ValueError): m.share('attendant',{'id':lesson['id'],'recipients':['unknown']})
        m.share('attendant',{'id':lesson['id'],'recipients':['elder']})
        self.assertEqual(m.summary('elder')['counts']['shared'],1)
        for a in ['empress','younger']:
            self.assertEqual(m.summary(a)['counts']['shared'],0)
            with self.assertRaises(ValueError): m.detail(a,{'type':'lesson','id':lesson['id']})
        m.revoke('attendant',{'kind':'record','id':src['id']})
        self.assertEqual(m.summary('elder')['counts']['shared'],0)
        self.assertEqual(m.summary('attendant')['metrics']['reviewed'],0)
        with self.assertRaises(ValueError): m.detail('elder',{'type':'lesson','id':lesson['id']})

    def test_legacy_db_rows_and_scope_preserved(self):
        # Original three-role schema, before newer browse indexes. No attendant record yet.
        with closing(sqlite3.connect(self.path)) as c, c:
            c.executescript('''
                CREATE TABLE aureiya_memory_records(
                    id TEXT PRIMARY KEY, agent TEXT NOT NULL, kind TEXT NOT NULL,
                    title TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL,
                    active INTEGER NOT NULL DEFAULT 1, request_id TEXT,
                    UNIQUE(agent, request_id));
                CREATE TABLE aureiya_memory_lessons(
                    id TEXT PRIMARY KEY, agent TEXT NOT NULL, source_id TEXT NOT NULL,
                    method TEXT NOT NULL, outcome TEXT NOT NULL, rating INTEGER NOT NULL,
                    created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                    FOREIGN KEY(source_id) REFERENCES aureiya_memory_records(id));
                CREATE UNIQUE INDEX aureiya_memory_current_review
                    ON aureiya_memory_lessons(agent,source_id) WHERE active=1;
                CREATE TABLE aureiya_memory_shares(
                    lesson_id TEXT NOT NULL, recipient TEXT NOT NULL,
                    created_at TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY(lesson_id,recipient),
                    FOREIGN KEY(lesson_id) REFERENCES aureiya_memory_lessons(id));
                CREATE INDEX aureiya_memory_owner_index
                    ON aureiya_memory_records(agent,active,created_at);
                INSERT INTO aureiya_memory_records VALUES('old-r','elder','archive','Старый архив','Старые сведения','2026-01-01',1,NULL);
                INSERT INTO aureiya_memory_records VALUES('old-private','empress','fact','Императрица','Частный текст','2026-01-02',1,NULL);
                INSERT INTO aureiya_memory_records VALUES('old-revoked','younger','fact','Отозвано','Не показывать','2026-01-02',0,NULL);
                INSERT INTO aureiya_memory_lessons VALUES('old-l','elder','old-r','Старый полезный способ','helped',4,'2026-01-02',1);
                INSERT INTO aureiya_memory_shares VALUES('old-l','younger','2026-01-03',1);
                INSERT INTO aureiya_memory_shares VALUES('old-l','empress','2026-01-03',0);
            ''')
        m=Memory(self.path)
        self.assertEqual(m.detail('elder',{'type':'record','id':'old-r'})['text'],'Старые сведения')
        self.assertEqual(m.detail('empress',{'type':'record','id':'old-private'})['text'],'Частный текст')
        self.assertEqual(m.detail('younger',{'type':'lesson','id':'old-l'})['method'],'Старый полезный способ')
        self.assertEqual(m.summary('younger')['counts']['fact'],0)
        self.assertEqual(m.summary('attendant')['counts']['all'],0)
        with self.assertRaises(ValueError): m.detail('empress',{'type':'lesson','id':'old-l'})
        with self.assertRaises(ValueError): m.detail('attendant',{'type':'lesson','id':'old-l'})
        m.add('attendant',{'kind':'fact','title':'Новая','text':'Личная память Аяри'})
        m.share('elder',{'id':'old-l','recipients':['younger','attendant']})
        again=Memory(self.path)
        self.assertEqual(again.summary('attendant')['counts']['all'],2)
        self.assertEqual(again.detail('attendant',{'type':'lesson','id':'old-l'})['method'],'Старый полезный способ')
        self.assertEqual(again.summary('elder')['metrics']['mean_rating'],4.0)
        self.assertEqual(again.summary('younger')['counts']['shared'],1)


if __name__ == '__main__':
    unittest.main()
