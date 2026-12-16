import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from core.project_store import load_project
from core.geometry import encode,decode
from core.layout import output_issue,place_mark
from core.pipeline import grade_template
from core.revisions import checked_revision,merge_rechecked_answer,revision_window
from core.spelling import spelling_window


PAPER=[195,270]


class RewrittenAnswerTests(unittest.TestCase):
    def setUp(self):
        ref=np.full((540,390,3),255,np.uint8)
        cv2.line(ref,(78,229),(186,229),(40,40,40),1)
        scan=ref.copy()
        cv2.putText(scan,'old',(85,216),cv2.FONT_HERSHEY_SIMPLEX,.45,(25,25,25),2)
        cv2.line(scan,(82,212),(122,212),(25,25,25),2)
        cv2.putText(scan,'new',(191,241),cv2.FONT_HERSHEY_SIMPLEX,.45,(25,25,25),2)
        self.ref=dict(encode(ref),pdf_mm=PAPER,paper_reference='physical_blank_v093')
        self.page=dict(encode(scan),pdf_mm=PAPER)
        self.q=dict(id='q',label='1',page=1,type='选词填空',prompt='Use the word bank',
                    rubric='准确拼写',answer='new',confirmed=True,write_box=[.20,.374,.48,.429],
                    layout_source='native_pdf_v084')
        self.box=[.488,.419,.538,.450]
        self.old=[.210,.370,.320,.409]
        self.raw_ink=[.212,.373,.323,.410]  # local difference only owns crossed-out ink

    def run_grading(self,kind='replaced',text='new',target='final',neighbor=False):
        def model(config,prompt,pages):
            self.assertIn('final_answer_bbox',prompt)
            self.assertNotIn('Use the word bank',prompt)
            self.assertEqual(len(pages),1)
            # Compute the actual source crop from the same public crop
            # contract, rather than simulating a full-page model coordinate.
            from core.spelling import spelling_window
            from core.revisions import revision_window
            evidence={'ink_state':'ink','ink_bbox':self.raw_ink}
            b=revision_window(self.q,evidence,spelling_window(self.q,evidence),True)
            w,h=390,540
            b=[int(b[0]*w)/w,int(b[1]*h)/h,int(b[2]*w+.999)/w,int(b[3]*h+.999)/h]
            self.assertGreaterEqual((b[2]-b[0])*w,25)
            self.assertLessEqual(self.box[2],b[2])
            self.assertLessEqual(self.box[3],b[3])
            self.assertGreaterEqual(decode(pages[0]).shape[0],65)
            def local(box):
                return [(v-b[i%2])/(b[i%2+2]-b[i%2]) for i,v in enumerate(box)]
            final={'final':local(self.box),'old':local(self.old),'missing':None}[target]
            return json.dumps(dict(items=[dict(id='q',revision=kind,is_blank=kind=='cancelled',
                     transcription=text,literal_chars=list(text),uncertain=False,
                     final_answer_bbox=final,crossed_answer_bbox=local(self.old))])),{}
        evidence={'q':{'ink_state':'ink','ink_bbox':self.raw_ink}}
        peers=[self.q]+([dict(self.q,id='neighbor',write_box=[.488,.421,.59,.454])] if neighbor else [])
        with patch('core.pipeline.prepare_submission',return_value={1:(self.page,{})}), \
             patch('core.ink.analyze_ink',return_value=evidence),patch('core.engine.call_model',side_effect=model) as call:
            r=grade_template({},peers,[self.ref],{'mapping':[1],'pages':[self.page]},PAPER,
                             lambda _:None,only_ids={'q'})['results'][0]
        self.assertEqual(call.call_count,1)
        return r

    def test_check_and_circle_use_retained_writing_beyond_blank(self):
        for text,verdict in [('new','correct'),('nuw','incorrect')]:
            r=self.run_grading(text=text)
            self.assertEqual(r['verdict'],verdict)
            self.assertFalse(r['geometry_review'])
            self.assertEqual(r['all_ink_bbox'],self.raw_ink)
            self.assertAlmostEqual(r['final_answer_bbox'][0],self.box[0])
            self.assertGreater(r['mark_box'][0],self.old[2])
            self.assertAlmostEqual((r['mark_box'][0]+r['mark_box'][2])/2,(self.box[0]+self.box[2])/2)
            self.assertEqual(place_mark(dict(r),self.q,PAPER)['mark_box'],r['mark_box'])

    def test_invalid_or_neighbor_box_never_falls_back_to_crossed_ink(self):
        for r in (self.run_grading(target='old'),self.run_grading(target='missing'),
                  self.run_grading(neighbor=True)):
            self.assertEqual(r['verdict'],'correct')
            self.assertIsNone(r.get('final_answer_bbox'))
            self.assertTrue(r.get('template_mark_fallback'))
            self.assertIsNone(output_issue(r))

    def test_multiple_live_answers_and_only_cancelled_ink(self):
        r=self.run_grading(kind='ambiguous')
        self.assertEqual(r['verdict'],'needs_review')
        r=self.run_grading(kind='cancelled',text='',target='missing')
        self.assertTrue(r['is_blank'])
        self.assertEqual(r['verdict'],'incorrect')
        self.assertIsNone(r['final_answer_bbox'])

    def test_recheck_does_not_replace_teacher_verdict(self):
        r=dict(id='q',teacher_verdict=True,transcription='new',verdict='incorrect',reviewed=True)
        new=self.run_grading()
        self.assertTrue(merge_rechecked_answer(r,new))
        self.assertEqual(r['verdict'],'incorrect')
        self.assertEqual(r['final_answer_bbox'],new['final_answer_bbox'])
        new['transcription']='other'
        self.assertFalse(merge_rechecked_answer(r,new))

    @unittest.skipUnless(os.environ.get('GRADEDESK_PROJECT10_PRINT'),'需要项目10的打印反馈副本')
    def test_real_scan_keeps_rewrites_next_to_and_below_crossed_words(self):
        p=load_project(Path(os.environ['GRADEDESK_PROJECT10_PRINT']))
        # Hand-labeled boxes on this test fixture only; application never uses them.
        checked={'pushed':([.371,.575,.451,.600],[.212,.579,.353,.604]),
                 'coldest':([.616,.588,.724,.623],[.422,.608,.571,.631]),
                 'hungry':([.602,.650,.702,.682],[.463,.631,.577,.663])}
        run=p['runs'][2]
        scan=decode(run['review_pages']['1']);ref=decode(p['blank'][0])
        qs={q['id']:q for q in p['questions']}
        for row in run['original_results']:
            if row['transcription'] not in checked or row.get('note','').find('划掉')<0:continue
            q=qs[row['id']]
            final,old=checked[row['transcription']]
            crop=revision_window(q,row,spelling_window(q,row),True)
            def local(box):
                return [(v-crop[i%2])/(crop[i%2+2]-crop[i%2]) for i,v in enumerate(box)]
            data=dict(revision='replaced',transcription=row['transcription'],
                      final_answer_bbox=local(final),crossed_answer_bbox=local(old))
            state,box=checked_revision(data,q,list(qs.values()),crop,scan,ref,row['ink_bbox'])
            self.assertEqual(state,'replaced')
            self.assertIsNotNone(box,row['transcription'])
            mark=place_mark(dict(row,final_answer_bbox=box,ink_bbox=box),q,PAPER)['mark_box']
            self.assertGreater((mark[0]+mark[2])/2,old[2],row['transcription'])
            del checked[row['transcription']]
        self.assertFalse(checked)
