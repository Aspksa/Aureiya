"""End-to-end route integration for personal service, without real cloud calls."""
import tempfile
import unittest
from pathlib import Path
from server import Application

class AyariIntegration(unittest.TestCase):
    def test_local_routes_scope_and_backup(self):
        calls=[]
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'court.sqlite3'
            app=Application(path,provider=lambda *a: calls.append(a))
            task=app.route('/api/tools/action',{'agent':'attendant','action':'task_add','title':'Личный план','note':'Только хозяину','all_day_date':'2027-01-19'})
            self.assertEqual(task['all_day_date'],'2027-01-19')
            self.assertIsNone(task['due_at'])
            self.assertEqual(app.state('attendant','chat')['view'],'tools')
            self.assertNotIn('Только хозяину',str(app.state('elder','tools')))
            for agent in ('empress','elder','younger'):
                for action in ('backup','plan','preferences'):
                    with self.assertRaises(ValueError):
                        app.route('/api/ayari/action',{'agent':agent,'action':action})
            result=app.route('/api/ayari/action',{'agent':'attendant','action':'backup'})
            self.assertEqual(result['integrity'],'ok')
            self.assertTrue((path.parent/result['relative_path']).is_file())
            self.assertEqual(calls,[])
