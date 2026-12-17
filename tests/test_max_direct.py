import unittest
from unittest.mock import patch
from core.vision_layout import primary_layout,reconcile,candidates

class MaxGeometry(unittest.TestCase):
    def setUp(self):
        self.q=dict(page=1,id='P1:P1-Q3-4',label='Task 2',group='阅读',number_bbox=[.1,.2,.3,.4],
                    layout_source='ruled_proposal',write_box=[.1,.2,.3,.4],answer='example')
        self.b=[.2,.86,.88,.91]
        self.work=({}, {1:(None,{(3,4):self.b})})
    def test_task_direct(self):
        with patch('core.auto_layout.auto_layout') as local,patch('core.vision_layout._call') as flash:
            rows,report,_=primary_layout([self.q],[{}],self.work,print)
            local.assert_not_called()
            flash.assert_not_called()
        self.assertEqual(rows[0]['write_box'],self.b)
        self.assertEqual(report[0]['max_direct'],1)
        self.assertNotIn('number_bbox',rows[0])
        self.assertEqual(rows[0]['answer'],'example')
    def test_manual(self):
        q=dict(self.q,layout_source='manual')
        reconcile([q],self.work,None,print)
        self.assertNotEqual(q['write_box'],self.b)
    def test_duplicate(self):
        row=[1,1,10,100,120,150]
        self.assertFalse(candidates(dict(items=[row,row])))
        qs=[self.q,self.q.copy()]
        reconcile(qs,self.work,None,print)
        self.assertNotEqual(self.q['write_box'],self.b)
    def test_incomplete(self):
        other=dict(self.q,id='Q3-5')
        with patch('core.auto_layout.auto_layout',return_value=([self.q,other],[])):
            rows,_,_=primary_layout([self.q,other],[{}],self.work,print)
        self.assertEqual(rows[0]['write_box'],self.b)
        self.assertEqual(rows[1],other)

    def test_retry_missing_numbers(self):
        from core.vision_layout import _locate
        with patch('core.vision_layout._image',return_value=object()),patch('core.vision_layout._call',side_effect=[
            {'questions':[{'bbox_2d':[1,2,3,4]}]}, {'items':[[3,4,200,860,880,910]]}]) as call:
            found=_locate({},[{}],None,lambda s:None)
            self.assertEqual(found[1][1][3,4],self.b)
            self.assertEqual([x.args[1] for x in call.call_args_list],['qwen4-max','qwen4-max'])
