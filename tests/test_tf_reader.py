import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from core.project_store import load_project
from core.choices import is_tf_question, recover_choice_review
from core.geometry import decode
from core.layout import review_issue
from core.tf_reader import grade_tf_group, has_previous_tail, morphology_letter
from core.glyph_rescue_agent import build_crop


class TFReaderTest(unittest.TestCase):
    def setUp(self):
        self.q = dict(id='q', label='1', page=2, group='一', type='判断题', answer='F',
                      confirmed=True, write_box=[.4,.40,.5,.45])
        self.ref = np.full((600,400,3),255,np.uint8)
        self.scan = self.ref.copy()
        cv2.line(self.scan,(177,247),(177,263),(0,0,0),2)
        cv2.line(self.scan,(177,247),(187,247),(0,0,0),2)
        cv2.line(self.scan,(177,253),(184,253),(0,0,0),2)
        self.config = dict(url='https://first.example/v1', model='first',
                           _tie_breaker=dict(url='https://second.example/v1',model='precision'))
        self.box = [.435,.408,.475,.442]

    def read(self, readings, evidence=None):
        crop = build_crop(self.scan,self.q,scale=1.5)
        x,y,u,v = crop.view
        coords = [round((p-origin)*1000/width) for p,origin,width in
                  zip(self.box,(x,y,x,y),(u-x,v-y,u-x,v-y))]
        replies = [(json.dumps(dict(items=[dict(id='q',answer_bbox=coords,confidence='high',**fields)])),{})
                   for fields in readings]
        logs = []
        ink = {'q':dict(ink_state='ink',ink_bbox=evidence or self.box)}
        with patch('core.tf_reader.engine.call_model',side_effect=replies) as call:
            row, = grade_tf_group(self.config,[self.q],self.scan,self.ref,ink,{},(195,270),logs.append)
        self.assertEqual(call.call_count,len(replies))
        return row

    def test_classification_and_morphology(self):
        self.assertTrue(is_tf_question(self.q))
        q = {**self.q,'type':'选择题'}
        self.assertFalse(is_tf_question(q))
        peer = {**q,'id':'other','answer':'T'}
        self.assertTrue(is_tf_question(q,[peer]))
        self.assertFalse(is_tf_question(q,[{**peer,'answer':'A'}]))
        f = dict(horizontal_bar_count=2,bar_side='right_only',letter='F')
        self.assertEqual(morphology_letter(dict(confidence='high',**f)),'F')
        self.assertEqual(self.read([f])['verdict'],'correct')
        held = self.read([{**f,'letter':'T'},f])
        self.assertTrue(review_issue(held))
        self.assertFalse(recover_choice_review(self.q,held))

    def test_narrow_and_previous_tail_require_second_reading(self):
        f = dict(horizontal_bar_count=2,bar_side='right_only',letter='F')
        t = dict(horizontal_bar_count=1,bar_side='both_sides',letter='T')
        narrow = [.440,.406,.450,.443]
        self.assertEqual(self.read([f,f],narrow)['tf_status'],'resolved')
        self.assertEqual(self.read([f,t],narrow)['verdict'],'needs_review')
        cv2.line(self.scan,(193,221),(193,242),(0,0,0),2)
        self.assertTrue(has_previous_tail(self.scan,self.ref,self.q['write_box']))
        held = self.read([f,t])
        self.assertTrue(held['tf_recheck'])
        self.assertEqual(held['read_box'],held['review_read_box'])

    def test_raw_parentheses_remain_and_guide_does_not_overpaint(self):
        cv2.circle(self.scan,(160,254),9,(0,0,0),1)
        crop = build_crop(self.scan,self.q,scale=1.5)
        image = decode(crop.image)
        x,y,u,v = crop.view
        self.assertAlmostEqual(image.shape[1],(u-x)*400*1.5,delta=1)
        self.assertGreater(int(np.sum(image.min(axis=2)<75)),75)


@unittest.skipUnless(os.getenv('GRADEDESK_U4_SAMPLE'),'需要 U4 真实扫描')
class RealTFReaderTest(unittest.TestCase):
    def test_p038_prior_tail_and_narrow_f(self):
        project=load_project(Path(os.environ['GRADEDESK_U4_SAMPLE']))
        key='P2:P2-Q4-5'
        question=next(q for q in project['questions'] if q['id']==key)
        run=next(r for r in project['runs'] if r['submission']==37)
        template=project['blank'][1]
        scan=decode(run['review_pages']['2'])
        ref=decode(template)
        self.assertTrue(has_previous_tail(scan,ref,question['write_box']))
        # Box measured on the real retained F. Only the remote reply is mocked.
        h,w=scan.shape[:2]
        letter_box=[149/w,1407/h,162/w,1446/h]
        config=dict(url='https://mock.invalid/v1',model='flash',_grading_mode='precise',
                    _tie_breaker=dict(url='https://mock.invalid/v1',model='max'))
        original=build_crop(scan,question,scale=1.5)
        x,y,u,v=original.view
        box=[round((p-origin)*1000/delta) for p,origin,delta in
             zip(letter_box,(x,y,x,y),(u-x,v-y,u-x,v-y))]
        read={'id':key,'letter':'F','horizontal_bar_count':2,'bar_side':'right_only',
              'confidence':'high','answer_bbox':box}
        from core.pipeline import grade_template
        prepared={2:(run['review_pages']['2'],run['registrations']['2'].copy())}
        with patch('core.engine.call_model',return_value=(json.dumps({'items':[read]}),{})) as call:
            result=grade_template(config,project['questions'],project['blank'],project['submissions'][37],
                                  (195,270),lambda _:None,only_ids={key},prepared=prepared)
            row,=result['results']
        self.assertEqual(call.call_count,2)
        self.assertEqual((row['transcription'],row['verdict'],row['tf_status']),('F','incorrect','resolved'))
        self.assertTrue(row['tf_recheck'])
        self.assertFalse(review_issue(row))
