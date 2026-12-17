import unittest,tempfile
from pathlib import Path
from core.local_preferences import LocalPreferences
from core.grading_modes import connections,route_options,DEFAULT_ROUTES

class ModelChoices(unittest.TestCase):
    def test_defaults(self):
        for mode in ('fast','precise'):
            g,r,scope=connections({'timeout_seconds':80},'test','','',mode,official=True)
            self.assertEqual([g['model'],r['model']],list(DEFAULT_ROUTES[mode][:2]))
            self.assertEqual(scope,'risk' if mode=='precise' else 'issues')
            self.assertEqual(g.get('_tie_breaker',{}).get('model'),'qwen3.8-max' if mode=='precise' else None)

    def test_profiles(self):
        for mode,count in [('fast',20),('precise',60)]:
            options=route_options(mode)
            self.assertEqual(len(options),count)
            for name,route in options.items():
                g,r,s=connections({'timeout_seconds':80},'test','','',mode,official=True,selection=name)
                self.assertEqual(tuple(v['model'] for v in [g,r,g.get('_tie_breaker')] if v),route)
                self.assertEqual(len(route),len(set(route)))

    def test_preferences(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'models.json'
            values={m:list(route_options(m))[2] for m in DEFAULT_ROUTES}
            LocalPreferences(path).save_grade_routes(values)
            self.assertEqual(LocalPreferences(path).grade_routes(),values)
