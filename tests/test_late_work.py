import unittest
from types import SimpleNamespace
from core.late_work import append,late_work,make_papers,teacher_run
from core.roster_matcher import apply_roster_results
from core.scan_quality import enhanced_scan
from core.geometry import encode,decode
import numpy as np

class LateTests(unittest.TestCase):
    def setUp(self):
        self.b=dict(id='a',name='602',count=1,absent_student_ids=['x'])
        self.d=dict(blank=[{},{}],questions=[dict(page=1,id='q',write_box=[.1,.1,.2,.2])],
                    revision=1,submissions=[dict(batch_id='a',student_id='z')],runs=[])
        self.app=SimpleNamespace(project=self.d,checkpoint=lambda:None)
    def test_three(self):
        ps=make_papers(self.d,self.b,list(range(6)),False)
        ids=append(self.app,self.b,ps,[])
        self.assertEqual(ps[2]['pages'],[4,5])
        self.assertEqual([r[0] for r in late_work(self.d,'a',ids)],[1,2,3])
        apply_roster_results(self.d,self.b,dict(students=[dict(id='x',name='甲',number='3')]),{1:dict(raw_student_no='03')})
        self.assertEqual(self.b['absent_student_ids'],[])
        self.assertEqual(self.d['submissions'][0]['student_id'],'z')
    def test_teacher(self):
        ps=make_papers(self.d,self.b,[1,2],True)
        r=teacher_run(self.d['questions'],{1:({},{}),2:({},{})},['partial'])
        ids=append(self.app,self.b,ps,[r])
        self.assertEqual(late_work(self.d,'a',ids),[])
        self.assertEqual(r['results'][0]['score_ratio'],.5)
    def test_incomplete(self):
        with self.assertRaises(ValueError):make_papers(self.d,self.b,[1],False)
    def test_sdk(self):
        rgb=np.full((90,80,3),225,np.uint8);rgb[30]=[200,10,20]
        p=encode(rgb)
        out=enhanced_scan(lambda *a,**k:[p],None,None,False,lambda _:None,None,None)[0]
        self.assertTrue(np.array_equal(decode(out['raw_scan']),rgb))
        self.assertTrue(np.array_equal(decode(out)[30],rgb[30]))
        self.assertGreater(decode(out)[0,0,0],225)
