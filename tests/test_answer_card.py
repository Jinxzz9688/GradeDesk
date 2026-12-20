import unittest
from unittest.mock import patch
import numpy as np
from core.omr import read,rect,grade,suggest
from core.auto_review import grade_with_review
from core.geometry import encode
from core.layout import review_issue

class CardTests(unittest.TestCase):
    def setUp(self):
        self.boxes=[[.1,.4,.13,.42],[.14,.4,.17,.42]]
        self.q=dict(id='q',label='12',type='单选题',page=1,answer='B',confirmed=True,
                    omr_boxes=self.boxes,write_box=rect(self.boxes),layout_source='manual')
        self.a=np.full((1000,1000),255,dtype='uint8')
        self.reg={'alignment_checked':True}

    def test_fill_and_competition(self):
        self.assertFalse(read(self.a,self.boxes)[0])
        self.a[400:420,140:170]=0
        self.assertEqual(read(self.a,self.boxes)[0],'B')
        self.a[400:420,100:130]=0
        self.assertFalse(read(self.a,self.boxes)[0])

    def test_no_network(self):
        self.a[400:420,140:170]=0
        page=encode(np.repeat(self.a[:,:,None],3,axis=2))
        with patch('core.pipeline.read_group',side_effect=AssertionError),patch('core.dual_review.verify',side_effect=AssertionError):
            run=grade_with_review({'_grading_mode':'fast'},[self.q],[page],{'mapping':[1]},[210,297],lambda _:None,
                                  prepared={1:(page,self.reg)},reviewer={'model':'mock'})
        row=run['results'][0]
        self.assertFalse(review_issue(row))
        self.assertEqual(row['coordinate_space'],'template')
        self.assertEqual(row['verdict'],'correct')
        self.assertEqual(row['transcription'],'B')
        self.assertTrue(row['mark_box'])

    def test_wrong_and_changed_box(self):
        self.a[400:420,100:130]=0
        self.assertEqual(grade(self.q,self.a,self.reg,[210,297])['verdict'],'incorrect')
        self.q['write_box']=[.1,.1,.2,.2]
        with self.assertRaises(ValueError):grade(self.q,self.a,self.reg,[210,297])

    def test_map(self):
        self.assertIs(suggest(self.boxes,[self.q]),self.q)
        self.assertIsNone(suggest(self.boxes,[self.q,self.q]))
        self.assertIsNone(suggest(self.boxes,[dict(self.q,type='多选')]))

    def test_mixed(self):
        page=encode(np.repeat(self.a[:,:,None],3,axis=2))
        q2=dict(id='w',label='13',page=1,type='简答',answer='ok',write_box=[.1,.6,.5,.7],confirmed=True)
        def regular(config,initial,*args,**kwargs):
            self.assertEqual([r['id'] for r in initial['results']],['w'])
            return dict(initial,auto_review_summary={'resolved':0})
        rows=[dict(id='q',omr_levels=[0,0],verdict='needs_review'),dict(id='w',verdict='correct')]
        with patch('core.pipeline.grade_template',return_value=dict(results=rows,original_results=rows)),patch('core.auto_review.recheck_completed',side_effect=regular):
            r=grade_with_review({},[self.q,q2],[page],{'mapping':[1]},[210,297],lambda _:None,prepared={1:(page,self.reg)})
        self.assertEqual(r['results'],rows)
        self.assertEqual(r['auto_review_summary']['remaining'],1)
