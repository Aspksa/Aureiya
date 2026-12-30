import json
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

from memory import Memory


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / 'data.sqlite3'
        self.mem = Memory(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def result(self, agent='elder', request_id='r1'):
        return self.mem.record_result(agent, request_id, 'Проверь таблицу', 'Ошибка в третьей строке')

    def lesson(self, agent='elder', source=None, method='Сначала сверять итоговые строки', outcome='helped', rating=5):
        source = source or self.result(agent)
        return self.mem.review(agent, {'source_id':source['id'], 'method':method, 'outcome':outcome, 'rating':rating})

    def test_scoped_persistent_facts_preferences_archive(self):
        for kind in ('fact','preference','archive'):
            self.mem.add('elder', {'kind':kind,'title':'Таблица','text':'Предпочитаю короткие ответы'})
        m = Memory(self.path)
        self.assertEqual(len(m.state('elder')['records']), 3)
        self.assertEqual(m.state('elder')['metrics']['preferences'], 1)
        self.assertEqual(m.state('empress')['records'], [])
        self.assertEqual(m.state('younger')['records'], [])
        self.assertEqual(len(m.search('elder','таблица')['matches']), 3)
        self.assertEqual(m.search('younger','таблица')['matches'], [])
        json.dumps(m.state('elder'))

    def test_archive_review_source_and_share_only_method(self):
        src = self.mem.add('elder', {'kind':'archive','title':'Личный отчёт','text':'Секретные данные 123'})
        l = self.lesson(source=src)
        self.mem.share('elder', {'id':l['id'],'recipients':['younger']})
        younger = self.mem.state('younger')
        self.assertEqual(younger['records'], [])
        self.assertEqual(younger['lessons'], [])
        self.assertEqual(younger['shared'][0]['method'], l['method'])
        self.assertNotIn('source_id', younger['shared'][0])
        self.assertNotIn('Секретные данные', json.dumps(younger, ensure_ascii=False))
        self.assertEqual(self.mem.state('empress')['shared'], [])
        self.assertEqual(self.mem.search('younger','сверять')['matches'][0]['id'], l['id'])
        self.assertEqual(self.mem.search('younger','секретные')['matches'], [])

    def test_owner_review_only(self):
        src=self.result()
        with self.assertRaises(ValueError):
            self.lesson('younger',src)
        with self.assertRaises(ValueError):
            self.mem.review('elder',{'source_id':'missing','method':'Хорошо','outcome':'helped','rating':5})
        with self.assertRaises(ValueError):
            self.mem.add('elder',{'kind':'result','title':'Fake','text':'Fake'})
        l=self.lesson(source=src)
        self.assertEqual(l['verification'],'owner_review')
        self.assertEqual(self.mem.state('elder')['metrics']['reviewed_completed_results'],1)

    def test_revoke_record_invalidates_shares_and_metrics(self):
        src=self.result()
        l=self.lesson(source=src)
        self.mem.share('elder',{'id':l['id'],'recipients':['younger','empress']})
        self.mem.revoke('elder',{'kind':'record','id':src['id']})
        self.assertEqual(self.mem.state('elder')['metrics']['reviewed_completed_results'],0)
        self.assertEqual(self.mem.state('empress')['shared'],[])
        self.assertEqual(self.mem.state('younger')['shared'],[])
        with self.assertRaises(ValueError):
            self.mem.share('elder',{'id':l['id'],'recipients':['younger']})
        self.assertFalse(self.result()['active'])  # repeat does not restore revoked information

    def test_revision_invalidates_previous_shared_lesson(self):
        src=self.result()
        l=self.lesson(source=src)
        self.mem.share('elder',{'id':l['id'],'recipients':['younger']})
        new=self.lesson(source=src,method='Не сработало',outcome='failed',rating=1)
        self.assertNotEqual(new['id'],l['id'])
        self.assertEqual(self.mem.state('younger')['shared'],[])
        self.assertEqual(self.mem.state('elder')['metrics']['failed'],1)
        self.assertEqual(self.mem.state('elder')['metrics']['helped'],0)
        with self.assertRaises(ValueError):
            self.mem.share('elder',{'id':new['id'],'recipients':['empress']})

    def test_scope_replace_and_revoke(self):
        l=self.lesson()
        self.mem.share('elder',{'id':l['id'],'recipients':['younger','empress']})
        self.mem.share('elder',{'id':l['id'],'recipients':['empress']})
        self.assertFalse(self.mem.state('younger')['shared'])
        with self.assertRaises(ValueError):
            self.mem.revoke('younger',{'kind':'share','id':l['id']})
        self.mem.revoke('elder',{'kind':'share','id':l['id']})
        self.assertEqual(self.mem.state('empress')['shared'],[])
        self.assertEqual(len(self.mem.state('elder')['lessons']),1)
        self.mem.revoke('elder',{'kind':'lesson','id':l['id']})
        self.assertEqual(self.mem.state('elder')['lessons'],[])

    def test_idempotent_result_and_review(self):
        with ThreadPoolExecutor(max_workers=4) as executor:
            ids=list(executor.map(lambda _: self.result()['id'],range(8)))
        self.assertEqual(len(set(ids)),1)
        self.assertEqual(len(self.mem.state('elder')['records']),1)
        l1=self.lesson(); l2=self.lesson()
        self.assertEqual(l1['id'],l2['id'])
        with self.assertRaises(ValueError):
            self.mem.record_result('elder','r1','Другой вопрос','Ответ')

    def test_validation(self):
        with self.assertRaises(ValueError): self.mem.state('unknown')
        with self.assertRaises(ValueError): self.mem.add('elder',{'kind':[],'title':'X','text':'A'})
        with self.assertRaises(ValueError): self.mem.add('elder',{'kind':'fact','title':'','text':'A'})
        with self.assertRaises(ValueError): self.mem.search('elder',' ')
        src=self.result()
        with self.assertRaises(ValueError): self.lesson(source=src,rating=True)
        with self.assertRaises(ValueError): self.lesson(source=src,rating=1)
        l=self.lesson(source=src)
        with self.assertRaises(ValueError): self.mem.share('elder',{'id':l['id'],'recipients':['elder']})
        with self.assertRaises(ValueError): self.mem.share('elder',{'id':l['id'],'recipients':[{}]})
        with self.assertRaises(ValueError): self.mem.share('elder',{'id':l['id'],'recipients':[]})


if __name__ == '__main__':
    unittest.main()
