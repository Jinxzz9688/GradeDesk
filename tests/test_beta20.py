import unittest
from core.dual_review import _merge
from core.auto_review import review_plan
from core.grading_modes import connections,route_options

class Balanced(unittest.TestCase):
    def setUp(self):
        self.q=dict(id='a',confirmed=True,type='选词填空',answer='a drop of',write_box=[.1,.1,.2,.2])
        self.a=dict(id='a',transcription='a dropof',verdict='needs_review',mark_box=self.q['write_box'])
        self.b=dict(self.a,transcription='a drop of',verdict='correct')

    def test_spacing(self):
        self.assertEqual(_merge(self.a,self.b,self.q)[0]['verdict'],'correct')
        a=dict(self.a,transcription='amusement park',literal_chars=list('amusem entpark'))
        b=dict(self.b,transcription='amusem ent park',verdict='needs_review')
        self.assertEqual(_merge(a,b,dict(self.q,answer='amusement park'))[0]['verdict'],'correct')

    def test_guards(self):
        for patch in [dict(uncertain=True),dict(crop_suspect=True),dict(transcription='a droof'),
                      dict(literal_chars=list('a drap of')),dict(revision_state='ambiguous')]:
            self.assertNotEqual(_merge(self.a,dict(self.b,**patch),self.q)[0]['verdict'],'correct')
        self.assertNotEqual(_merge(self.a,dict(self.b,verdict='needs_review'),dict(self.q,answer='capital'))[0]['verdict'],'correct')

    def test_risk(self):
        def plan(**changes):
            return review_plan([dict(self.b,**changes)],[self.q],scope='risk',independent=True)
        self.assertFalse(plan())
        choice=dict(self.q,type='选择题',answer='B')
        self.assertTrue(review_plan([dict(self.b,transcription='B')],[choice],scope='risk',independent=True))
        for patch in [dict(verdict='partial'),dict(verdict='incorrect',is_blank=True),
                      dict(crop_suspect=True),dict(verdict='needs_review')]:
            self.assertTrue(plan(**patch))
        self.assertFalse(plan(reviewed=True,verdict='partial'))
        label=next(iter(route_options('precise')))
        self.assertEqual(connections(dict(timeout_seconds=80),'test','','','precise',official=True,selection=label)[2],'all')
