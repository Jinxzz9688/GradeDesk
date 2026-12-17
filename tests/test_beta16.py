import unittest
from unittest.mock import patch
from core.vision_layout import _locate
from core.ink import analyze_ink
from core.grading_modes import connections,choice_profile
import numpy as np

class Beta16(unittest.TestCase):
    def test_missing_prompt(self):
        q=dict(id='Q6-9',page=1,label='Task 2',prompt='Which animal?',answer='SECRET')
        with patch('core.vision_layout._image',return_value=None),patch('core.vision_layout._call',side_effect=[
                dict(items=[[6,9,100,900,700,903]]),dict(items=[[6,9,100,879,700,903]])]) as call:
            r=_locate({},[{}],None,lambda _:None,[q])
            self.assertIn('Which animal?',call.call_args.args[2])
            self.assertNotIn('SECRET',call.call_args.args[2])
            self.assertEqual(r[1][1][6,9],[.1,.879,.7,.903])

    def test_ink_overflow(self):
        blank=np.full((1000,800,3),255,np.uint8)
        scan=blank.copy()
        for x in range(235,425,13):scan[310:329,x:x+5]=30
        q=dict(id='Q2-7',page=1,write_box=[.3,.30,.41,.34],layout_source='qwen4_direct',ink_row_y=.32)
        ink=analyze_ink(blank,scan,[q])
        self.assertGreater(ink[q['id']]['ink_bbox'][2],.51)

    def test_missing_space(self):
        from core.spelling import spelling_verdict
        r=spelling_verdict(dict(id='x',answer='high school'),dict(transcription='highschool',
            literal_chars=list('highschool')),(['high school'],False),True)
        self.assertEqual(r['verdict'],'needs_review')

    def test_scope(self):
        for mode in ('precise','fast'):
            c,r,s=connections({'timeout_seconds':60},'local-key','','',mode,official=True)
            self.assertEqual(s,'risk' if mode=='precise' else 'issues')
            self.assertEqual(choice_profile(c,r,[dict(type='选择',answer='A',confirmed=True)])['model'],c['model'])
