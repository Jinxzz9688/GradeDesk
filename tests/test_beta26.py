import unittest
from unittest.mock import patch
from core.grading_modes import connections,route_choices
from core.card_judge import judge_pending,adjudicate

class CardTests(unittest.TestCase):
    def test_route(self):
        def profile(m,sel=None):
            return connections(dict(timeout_seconds=85,max_calls=51,token_stop=250000),'dummy','','',m,official=True,selection=sel)[0]
        self.assertFalse(profile('fast').get('_card_judge'))
        self.assertTrue(profile('precise')['_card_judge'])
        self.assertEqual(profile('precise')['_tie_breaker']['model'],'qwen3.8-max')
        self.assertEqual(profile('precise',route_choices('precise')[3])['_tie_breaker']['model'],'qwen4-max')

    def test_scope(self):
        rows=[dict(id=i,verdict='needs_review') for i in range(5)]
        rows[1]['teacher_verdict']='correct'
        rows[2]['manual_mark']=True
        rows[3]['verdict']='correct'
        run=dict(results=rows)
        with patch('core.card_judge.card',return_value=('prompt',[])),patch('core.card_judge.ask',return_value={'items':[{}]}) as ask:
            judge_pending({'_tie_breaker':{'model':'test'}},run,[dict(id=i,confirmed=True) for i in range(5)],None,None,lambda _:None,targets=set(range(4)))
            self.assertEqual(ask.call_count,1)
            self.assertFalse(rows[0]['card_judge']['accepted'])
            self.assertEqual(rows[0]['verdict'],'needs_review')

    def test_guard(self):
        for flag in ('reviewed','crop_suspect','other_choice_box','manual_mark','teacher_verdict'):
            self.assertFalse(adjudicate({flag:True},{'confirmed':True},dict(answer='x',reason='ok',confidence='high',blank=False,verdict='correct'),None))
