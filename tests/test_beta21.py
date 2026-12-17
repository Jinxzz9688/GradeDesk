import unittest
from core.dual_review import _merge

class Decisions(unittest.TestCase):
    def test_six(self):
        def read(text,**extra):
            row=dict(id='q',verdict='incorrect',transcription=text,mark_box=[.2,.2,.3,.3],answer_bbox=[.2,.2,.3,.3])
            return dict(row,**extra)
        def check(answer,a,b,expected,kind='选词填空'):
            q=dict(id='q',confirmed=True,type=kind,answer=answer)
            result,state=_merge(a,b,q)
            self.assertEqual((result['verdict'],result['transcription'],state),('incorrect',expected,'resolved'))
        check('more than',read('empery',revision_state='in_place',uncertain=True,verdict='needs_review'),read('emperors',revision_state='replaced'),'emperors')
        check('B',read('L'),read('C'),'C','选择题')
        check('modern building',read('modern buildings',revision_state='replaced',final_answer_bbox=[.1,.1,.4,.2]),
              read('modern',revision_state='replaced',final_answer_bbox=[.1,.1,.2,.2]),'modern buildings')
        check('bored',read('emperors',revision_state='replaced'),read('',uncertain=True,verdict='needs_review'),'emperors')
        check('capital',read('a drop of',verdict='needs_review'),read('a dropof',verdict='needs_review'),'a drop of')
        check('历史建筑',read('生'),read('性'),'性','英译中')
        check('B',read('',model_request_failed=True,verdict='needs_review'),read('C'),'C','选择题')

    def test_guard(self):
        q=dict(id='q',confirmed=True,type='选择题',answer='B')
        a=dict(id='q',verdict='incorrect',transcription='L',mark_box=[.1,.1,.2,.2])
        for text in ('AB','B','L?'):
            r,state=_merge(a,dict(a,transcription=text),q)
            self.assertNotEqual(state,'resolved')
