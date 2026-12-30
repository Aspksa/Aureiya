import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from memory import Memory


class MemoryBrowseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'data.sqlite3'
        self.memory = Memory(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, agent='elder', kind='fact', title='Запись', body='Данные'):
        return self.memory.add(agent,{'kind':kind,'title':title,'text':body})

    def learn(self, agent='elder', body='СЕКРЕТНОЕ содержание'):
        source=self.add(agent,'archive','Архив',body)
        lesson=self.memory.review(agent,{'source_id':source['id'],'method':'Проверять строки перед ответом','outcome':'helped','rating':5})
        return source,lesson

    def test_bulk_summary_page_and_exact_detail(self):
        # Same timestamp, long bodies and two agents. Verify output size and stable pagination;
        # no reliance on full legacy state() for listing, detail, search, or summary.
        large='Длинный текст. '*750
        with self.memory.db() as c:
            items=[(f'bulk-{i:04d}','elder','fact' if i%2 else 'archive',f'Запись {i}',large+f' МЕТКА-{i}', '2026-01-01T00:00:00+00:00') for i in range(1205)]
            c.executemany('INSERT INTO aureiya_memory_records(id,agent,kind,title,text,created_at) VALUES(?,?,?,?,?,?)',items)
            c.execute('INSERT INTO aureiya_memory_records(id,agent,kind,title,text,created_at) VALUES(?,?,?,?,?,?)',('other','younger','fact','Запись','Чужая МЕТКА-1204','2026-01-02T00:00:00+00:00'))
        with patch.object(self.memory,'state',side_effect=AssertionError('full state must not load')):
            overview=self.memory.summary('elder')
            self.assertEqual(overview['counts']['all'],1205)
            self.assertEqual(overview['counts']['fact'],602)
            self.assertEqual(overview['counts']['archive'],603)
            all_ids=[]
            for i in range(0,1205,50):
                page=self.memory.browse('elder',{'limit':50,'offset':i})
                self.assertEqual(page['total'],1205)
                self.assertLessEqual(len(page['items']),50)
                self.assertTrue(all('text' not in row and len(row['excerpt'])<=280 for row in page['items']))
                self.assertLess(len(json.dumps(page,ensure_ascii=False)),35000)
                all_ids += [r['id'] for r in page['items']]
                self.assertEqual(page['has_more'],i+50<1205)
            self.assertEqual(all_ids,[f'bulk-{i:04d}' for i in range(1204,-1,-1)])
            selected=self.memory.browse('elder',{'category':'archive','query':'мЕтКа 1204'})
            self.assertEqual(selected['total'],1)
            self.assertEqual(selected['items'][0]['id'],'bulk-1204')
            self.assertTrue(selected['items'][0]['truncated'])
            self.assertEqual(self.memory.detail('elder',{'type':'record','id':'bulk-1204'})['text'],large+' МЕТКА-1204')
            self.assertEqual(self.memory.browse('elder',{'category':'fact','query':'МЕТКА 1204'})['total'],0)
            self.assertEqual(self.memory.browse('younger',{'query':'метка 1204'})['total'],1)
            self.assertTrue(self.memory.search('elder','1204')['matches'])
            with self.assertRaises(ValueError):
                self.memory.detail('younger',{'type':'record','id':'bulk-1204'})

    def test_scope_and_revocation_all_categories(self):
        source,lesson=self.learn()
        self.memory.share('elder',{'id':lesson['id'],'recipients':['younger']})
        self.add('elder','preference')
        self.add('elder','fact')
        self.memory.record_result('elder','test','Вопрос','Ответ')
        self.assertEqual(self.memory.summary('elder')['metrics'],self.memory.state('elder')['metrics'])
        self.assertEqual(self.memory.summary('elder')['counts'],{'all':5,'archive':1,'fact':1,'preference':1,'result':1,'lessons':1,'shared':0})
        c=self.memory.browse('elder',{'category':'lessons'})['items'][0]
        self.assertEqual(c['recipients'],['younger'])
        self.assertEqual(c['source_id'],source['id'])
        shared=self.memory.browse('younger',{'category':'all'})
        self.assertEqual(shared['total'],1)
        self.assertEqual(shared['counts']['shared'],1)
        self.assertEqual(shared['items'][0]['id'],lesson['id'])
        self.assertNotIn('source_id',shared['items'][0])
        detail=self.memory.detail('younger',{'type':'lesson','id':lesson['id']})
        self.assertTrue(detail['shared'])
        self.assertNotIn('source_id',detail)
        self.assertNotIn('recipients',detail)
        self.assertEqual(detail['method'],lesson['method'])
        self.assertEqual(self.memory.browse('younger',{'query':'секретное'})['total'],0)
        self.assertEqual(self.memory.browse('empress',{})['total'],0)
        with self.assertRaises(ValueError): self.memory.detail('empress',{'type':'lesson','id':lesson['id']})
        with self.assertRaises(ValueError): self.memory.detail('younger',{'type':'record','id':lesson['id']})
        self.memory.revoke('elder',{'kind':'record','id':source['id']})
        self.assertEqual(self.memory.browse('elder',{})['total'],3)
        self.assertEqual(self.memory.browse('younger',{})['total'],0)
        self.assertEqual(self.memory.summary('elder')['counts']['lessons'],0)
        with self.assertRaises(ValueError): self.memory.detail('younger',{'type':'lesson','id':lesson['id']})
        with self.assertRaises(ValueError): self.memory.detail('elder',{'type':'record','id':source['id']})

    def test_validation_literal_query_and_offset(self):
        self.add(body='100% СЁСТРЫ')
        self.add(body='100X другие')
        for data in ({'category':[]},{'limit':51},{'limit':True},{'offset':-1},{'offset':True},{'query':{}},{'query':'z'*501}):
            with self.assertRaises(ValueError): self.memory.browse('elder',data)
        self.assertEqual(self.memory.browse('elder',{'query':'%'})['total'],1)
        self.assertEqual(self.memory.browse('elder',{'query':'сёстры'})['total'],1)
        self.assertEqual(self.memory.browse('elder',{'query':"' OR 1=1 --"})['total'],0)
        self.assertEqual(self.memory.browse('elder',{'offset':50})['items'],[])
        self.assertFalse(self.memory.browse('elder',{'offset':50})['has_more'])
        self.assertIsNone(self.memory.summary('empress')['metrics']['mean_rating'])

if __name__ == '__main__':
    unittest.main()
