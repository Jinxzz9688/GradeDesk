import json
from math import radians,tan
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from core.project_store import load_project
from core.batching import latest_runs
from core.geometry import decode
from core.layout import review_issue
from core.glyph_rescue_agent import GlyphCrop
from core.tf_reader import fuse_tf_readings,grade_tf_group,local_f_strokes,morphology_letter


def read(key,letter,**extra):
    return {'id':key,'letter':letter,'confidence':'high','ambiguous':False,
            'horizontal_bar_count':2 if letter=='F' else 1,
            'bar_side':'right_only' if letter=='F' else 'both_sides',**extra}


def connection():
    base=dict(url='https://mock.invalid/v1',model='qwen3.8-max')
    return {**base,'_tf_reviewer':{**base,'model':'qwen3.7-plus'}}


class TFSideBarsTest(unittest.TestCase):
    def test_prose_that_describes_the_opposite_letter_does_not_pass(self):
        self.assertIsNone(morphology_letter(read('q','T',reason='本题符合F的特征。上一题的T已忽略。')))
        self.assertEqual(morphology_letter(read('q','F',reason='本题构成 F')), 'F')

    def test_local_two_right_bars_are_not_a_single_crossbar(self):
        arr=np.full((500,500,3),255,np.uint8)
        ref=arr.copy()
        q=dict(id='q',label='1',page=1,write_box=[.3,.4,.44,.47],answer='F',type='判断题')
        cv2.line(arr,(181,204),(181,230),(0,0,0),2)
        cv2.line(arr,(182,205),(197,205),(0,0,0),2)
        cv2.line(arr,(184,215),(194,215),(0,0,0),2)
        ev={'ink_state':'ink','ink_bbox':[.36,.407,.399,.463]}
        self.assertIsNotNone(local_f_strokes(arr,ref,q,ev))
        arr[213:219,:]=255
        cv2.line(arr,(181,205),(181,230),(0,0,0),2)
        self.assertIsNone(local_f_strokes(arr,ref,q,ev))


    def test_twelve_degree_stem_detects_f_and_rejects_t(self):
        ref=np.full((500,500,3),255,np.uint8)
        q=dict(id='q',label='1',page=1,write_box=[.30,.40,.44,.47],answer='F',type='判断题')
        evidence={'ink_state':'ink','ink_bbox':[.34,.40,.41,.466]}
        for angle in (-12,12):
            slope=tan(radians(angle))
            def sx(y):
                return 181+round((y-205)*slope)
            scan=ref.copy()
            cv2.line(scan,(sx(204),204),(sx(231),231),(0,0,0),2)
            cv2.line(scan,(sx(205),205),(sx(205)+13,205),(0,0,0),2)
            cv2.line(scan,(sx(216)+2,216),(sx(216)+11,216),(0,0,0),2)
            self.assertIsNotNone(local_f_strokes(scan,ref,q,evidence),angle)
            cv2.line(scan,(165,206),(165,230),(0,0,0),2)
            self.assertIsNone(local_f_strokes(scan,ref,q,evidence),angle)
            scan=ref.copy()
            cv2.line(scan,(sx(204),204),(sx(231),231),(0,0,0),2)
            cv2.line(scan,(sx(205)-10,205),(sx(205)+10,205),(0,0,0),2)
            self.assertIsNone(local_f_strokes(scan,ref,q,evidence),angle)

    def test_strong_t_inside_slot_yields_to_two_independent_f_signals(self):
        q=dict(id='q',label='1',page=1,type='判断题',answer='F',write_box=[.3,.4,.44,.47])
        box=[.35,.41,.39,.45];evidence={'ink_state':'ink','ink_bbox':box}
        crop=GlyphCrop({},[.25,.35,.50,.50])
        first=read('q','T',answer_bbox=[400,400,560,670])
        second=read('q','F')
        def fuse(checked=second,**kwargs):
            return fuse_tf_readings(q,evidence,first,checked,None,None,crop,None,True,(195,270),
                                    primary_strong=True,checked_strong=True,local_f=box,**kwargs)
        corrected=fuse()
        self.assertFalse(review_issue(corrected))
        self.assertEqual((corrected['verdict'],corrected['answer_bbox'],corrected['coordinate_space']),
                         ('correct',box,'template'))
        self.assertEqual(corrected['tf_decision'],'local_f_and_independent_read')
        self.assertTrue(review_issue(fuse(read('q','T'))))
        self.assertTrue(review_issue(fuse(read('q','F',**{'reason':'两个字母都未划掉'}))))
        self.assertTrue(review_issue(fuse(arbitration_required=True)))
        self.assertTrue(review_issue(fuse(arbitration_required=True,arbitrated=read('q','T'))))
        self.assertFalse(review_issue(fuse(arbitration_required=True,arbitrated=second)))

    def test_conflict_arbitration_reuses_focused_single_glyph_crop(self):
        q=dict(id='q',label='1',page=1,type='判断题',answer='F',write_box=[.30,.40,.44,.47])
        scan=np.full((500,500,3),255,np.uint8)
        box=[.35,.41,.39,.45]
        ink={'q':{'ink_state':'ink','ink_bbox':box}}
        config={**connection(),'tf_arbiter_model':'qwen3.8-pro'}
        responses=[read('q','T'),read('q','F'),read('q','F')]
        replies=[(json.dumps({'items':[item]}),{}) for item in responses]
        with patch('core.tf_reader.local_f_strokes',return_value=box),patch('core.engine.call_model',side_effect=replies) as call:
            row,=grade_tf_group(config,[q],scan,scan,ink,{},(195,270),lambda _:None)
        self.assertEqual(call.call_count,3)
        self.assertEqual(call.call_args_list[-1].args[0]['model'],'qwen3.8-pro')
        self.assertEqual(call.call_args_list[-1].args[2],call.call_args_list[-2].args[2])
        self.assertEqual(row['tf_decision'],'local_f_and_independent_read')


@unittest.skipUnless(os.environ.get('GRADEDESK_602_SAMPLE'),'需要本地 602 批次真卷')
class RealF117Test(unittest.TestCase):
    def test_teacher_reported_cases_are_no_longer_automatically_read_as_t(self):
        p=load_project(Path(os.environ['GRADEDESK_602_SAMPLE']))
        batch=[b for b in p['batches'] if b['name']=='602'][-1]
        runs=latest_runs(p,batch['id'])
        papers=[i for i,s in enumerate(p['submissions']) if s.get('batch_id')==batch['id']]
        peers=[q for q in p['questions'] if q['page']==2]
        ref=decode(p['blank'][1])
        for n,key in ((10,'P2:P2-Q4-5'),(12,'P2:P2-Q4-3')):
            run=runs[papers[n-1]]
            q=next(q for q in peers if q['id']==key)
            original=next(r for r in run['results'] if r['id']==key)
            scan=decode(run['review_pages']['2'])
            ink={r['id']:r for r in run['results'] if r['page']==2}
            self.assertIsNotNone(local_f_strokes(scan,ref,q,original))
            t=original.get('tf_reading') or read(key,'T')
            if t['letter']!='T':t=read(key,'T')
            def grade(recognized):
                replies=[(json.dumps({'items':[item]}),{}) for item in (t,recognized)]
                with patch('core.engine.call_model',side_effect=replies) as call:
                    row,=grade_tf_group(connection(),[q],scan,ref,ink,{},(195,270),lambda _:None,peers=peers)
                self.assertEqual(call.call_count,2)
                return row
            held=grade(read(key,'T'))
            self.assertTrue(review_issue(held))
            corrected=grade(read(key,'F'))
            self.assertFalse(review_issue(corrected))
            self.assertEqual(corrected['transcription'],'F')
            self.assertEqual(corrected['verdict'],'correct' if q['answer']=='F' else 'incorrect')
            self.assertTrue(original['teacher_verdict'])
