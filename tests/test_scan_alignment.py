import os
from pathlib import Path
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from core.project_store import load_project
from core.geometry import decode,encode
from core.pipeline import grade_template
from core.reference_pair import mark_blank_reference
from core.scan_alignment import prepare_submission


class AlignmentBeforeGradingTests(unittest.TestCase):
    def make_pages(self):
        h,w=1080,780
        template=np.full((h,w,3),255,np.uint8)
        for i in range(24):
            y=65+i*40
            cv2.putText(template,f'Question {i+1:02} - {i*i+17}',(85+i%4*75,y),
                        cv2.FONT_HERSHEY_SIMPLEX,.7,(0,0,0),2,cv2.LINE_AA)
        work=template.copy()
        # Distinct student ink near the top and bottom, with the same
        # spacing as the template before the scanner introduces its warp.
        for x,y in [(590,230),(580,830)]:
            cv2.circle(work,(x,y),12,(255,0,0),-1)
        warp=np.array([[.96,.007,31],[-.007,.95,42]],dtype=np.float64)
        scan=cv2.warpAffine(work,warp,(807,1100),borderValue=(255,255,255))
        original=encode(template);original['pdf_mm']=[195,270]
        mark_blank_reference(original,[195,270])
        return original,encode(scan),warp

    def test_student_alignment_crops_to_template_without_losing_marks(self):
        template,scan,_=self.make_pages()
        sub={'mapping':[1],'pages':[scan]};original=scan.copy()
        aligned,reg=prepare_submission([template],sub,[])[1]
        self.assertEqual(aligned['pdf_mm'],[195,270])
        image=decode(aligned)
        self.assertEqual(image.shape,decode(template).shape)
        red=(image[:,:,0]>200)&(image[:,:,1]<60)
        for lo,hi,x,y in [(200,260,590,230),(800,860,580,830)]:
            iy,ix=np.nonzero(red[lo:hi])
            self.assertGreater(len(ix),250)
            self.assertAlmostEqual(float(ix.mean()),x,delta=2)
            self.assertAlmostEqual(float(iy.mean())+lo,y,delta=2)
        self.assertTrue(reg['accepted'])
        self.assertEqual(scan,original)

    def test_both_faces_checked_before_first_model_call(self):
        template,scan,_=self.make_pages()
        blank=encode(np.full((1080,780,3),255,np.uint8))
        submission={'mapping':[1,2],'pages':[scan,blank]}
        with patch('core.engine.call_model') as model:
            with self.assertRaisesRegex(ValueError,'第2面对齐未通过'):
                first_question=dict(page=1,id='first',label='第一题',type='填空',prompt='Question',answer='yes',rubric='test',write_box=[.6,.18,.85,.24])
                grade_template({},[first_question],[template,template],submission,[195,270],lambda r:None)
            model.assert_not_called()

    def test_known_crop_cutting_off_answer_is_rejected(self):
        template,_,_=self.make_pages()
        raw=decode(template)
        # Matches still exist across most of the page, but no scan pixels
        # remain for the last question and its writing area.
        scan=encode(raw[:875])
        q=dict(page=1,id='bottom',label='最后一题',write_box=[.36,.87,.68,.92])
        with self.assertRaisesRegex(ValueError,'整份未发送'):
            prepare_submission([template],{'mapping':[1],'pages':[scan]},[q])

    @unittest.skipUnless(os.environ.get('GRADEDESK_PROJECT10_UPDATED'),'需要本地项目10样本')
    def test_six_original_scans_against_saved_blank(self):
        project=load_project(Path(os.environ['GRADEDESK_PROJECT10_UPDATED']))
        template=project['blank'][0]
        expected=decode(template).shape
        for submission in project['submissions']:
            aligned,reg=prepare_submission(project['blank'],submission,project['questions'])[1]
            self.assertEqual(decode(aligned).shape,expected)
            self.assertTrue(reg['accepted'])
