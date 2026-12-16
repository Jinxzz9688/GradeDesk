import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import fitz
import numpy as np

from core.project_store import load_project
from core.batching import print_plan
from core.engine import pdf_pages
from core.geometry import decode,encode
from core.pdf_reference import apply_native_pages,map_pdf_box
from core.pipeline import grade_template
from core.print_output import write_face_pdf
from core.reference_migration import migrate_student_reference
from core.reference_pair import (STUDENT_REFERENCE,answer_source_pages,build_student_templates,build_templates,
                                 map_answer_geometry,reusable_blank_scans,student_reference_scans)
from test_physical_template_ink import make_pdf


def sheet(img,name='student'):
    return dict(encode(img,name),pdf_mm=[195,270])


class StudentPaperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with make_pdf() as doc:cls.source=pdf_pages(doc.tobytes(),'original A4')[0]
        cls.matrix=np.float64([[.853,0,46],[0,.852,61]])
        cls.empty=cv2.warpAffine(decode(cls.source),cls.matrix,(1106,1531),borderValue=(255,255,255))
        a=cls.empty.copy()
        a[640:663,300:323]=(173,0,35)
        cls.anchor=sheet(a)
        cls.template=build_templates([cls.source],[cls.anchor],student_reference=True)[0]

    def test_clean_answer_source_and_paper_are_separate(self):
        p=self.template
        self.assertEqual(p['reference_kind'],STUDENT_REFERENCE)
        self.assertEqual(answer_source_pages([p]),[self.source])
        self.assertFalse(np.any(decode(p)[640:663,300:323,1]<240))
        self.assertEqual(reusable_blank_scans([p]),[])
        f=next(f for f in self.source['native_fields'] if f['label']=='2')
        q=apply_native_pages([dict(id='q',page=1,field_id=f['field_id'],field_slot=2)],[p])[0]
        expected=map_pdf_box(f['lines'][1],self.source['native_size'],self.matrix,
                             p['source_pdf_registration']['source_size'],[1106,1531],.003)
        np.testing.assert_allclose(q['write_box'],expected,atol=.0025)
        q=map_answer_geometry([dict(page=1,bbox=[.23,.31,.34,.36])],[p])[0]
        self.assertGreater(q['bbox'][1],.32)

    def test_student_pdf_and_matched_sides_are_required(self):
        for src,scans in (([self.source],[]),([],[self.anchor]),([self.source]*2,[self.anchor])):
            with self.assertRaises(ValueError):
                build_templates(src,scans,student_reference=True)
        b={**self.anchor,'name':'reverse'}
        self.assertEqual([p['name'] for p in student_reference_scans(
             {'mapping':[2,1],'pages':[b,self.anchor]},2)],['student','reverse'])
        with self.assertRaises(ValueError):student_reference_scans({'mapping':[1],'pages':[b]},2)
        with self.assertRaisesRegex(ValueError,'同一套'):
            build_templates([self.source],[sheet(np.full_like(self.empty,255))],student_reference=True)

    def test_one_scan_picks_the_unique_matching_page_of_two(self):
        with fitz.open() as doc:
            other=doc.new_page()
            for i in range(15):
                other.insert_text((70+i%4*20,55+39*i),f'A very different science handout {i**2}: volcanoes.')
            other=pdf_pages(doc.tobytes(),'does not match')[0]
        out=build_student_templates([other,self.source],[self.anchor])
        self.assertEqual(answer_source_pages(out),[self.source])
        out=build_student_templates([self.source,self.source],[self.anchor],selection='2')
        self.assertEqual(answer_source_pages(out),[self.source])
        with self.assertRaisesRegex(ValueError,'无法唯一'):
            build_student_templates([self.source,self.source],[self.anchor])

    def test_projected_baseline_cannot_claim_blank_from_absent_ink(self):
        p=self.template
        q=dict(id='q',label='1',page=1,type='选择题',prompt='Select the correct option',
               answer='D',rubric='只选一个字母',confirmed=True,
               write_box=[.10,.11,.18,.15],layout_source='native_pdf_v084')
        scan=dict(self.anchor)
        raw=json.dumps({'items':[dict(id='q',transcription='d',uncertain=False,is_blank=False)]})
        with patch('core.ink.analyze_ink',return_value={'q':dict(ink_bbox=None,ink_state='no_ink')}), \
             patch('core.engine.call_model',return_value=(raw,{})) as model:
            result=grade_template({},[q],[p],dict(mapping=[1],pages=[scan]),[195,270],lambda _:None)['results'][0]
        self.assertEqual(result['verdict'],'correct')
        self.assertFalse(result['is_blank'])
        self.assertFalse(result['geometry_review'])
        self.assertTrue(result.get('template_mark_fallback'))
        self.assertIsNotNone(result['mark_box'])
        self.assertIn('可另给 answer_bbox',model.call_args.args[1])

    def test_reframe_saved_marks_then_export_in_physical_order(self):
        old=sheet(cv2.warpAffine(decode(self.source),np.float64([[.876,0,18],[0,.873,18]]),
                                  (1106,1531),borderValue=(255,255,255)))
        box=[.35,.28,.40,.31]
        q=dict(id='q',label='1',page=1,write_box=box,answer='a',confirmed=True)
        row=dict(id='q',page=1,verdict='incorrect',reviewed=True,mark_box=box,answer_bbox=box)
        subs=[dict(name=str(i+1),batch_id='batch',mapping=[1],pages=[self.anchor]) for i in range(2)]
        runs=[dict(submission=i,revision=1,coordinate_space='template',review_pages={'1':old},
                   results=[row]) for i in (1,0)]
        project=dict(blank=[old],submissions=subs,runs=runs,questions=[q],revision=1)
        fixed_q,fixed_runs,failed=migrate_student_reference(project,[self.template],[195,270])
        self.assertEqual(failed,0)
        self.assertEqual(project['runs'][0]['results'][0]['mark_box'],box)
        self.assertEqual(fixed_q[0]['answer'],'a')
        self.assertTrue(fixed_q[0]['confirmed'])
        self.assertTrue(fixed_runs[0]['results'][0]['reviewed'])
        self.assertGreater(fixed_runs[0]['results'][0]['mark_box'][1],box[1]+.015)
        self.assertEqual(fixed_runs[0]['results'][0]['mark_box'],fixed_q[0]['write_box'])
        updated={**project,'revision':2,'blank':[self.template],'runs':runs+fixed_runs}
        plan=print_plan(updated,'batch',1,require_calibration=False)
        with tempfile.TemporaryDirectory() as tmp:
            out,manifest,_=write_face_pdf(plan,1,[195,270],[0,0],Path(tmp))
            self.assertEqual([item['纸张编号'] for item in manifest],['1','2'])
            with fitz.open(out) as doc:
                self.assertEqual([p.get_label() for p in doc],['Sheet-001','Sheet-002'])
                self.assertAlmostEqual(doc[0].rect.height*25.4/72,270,places=3)
                self.assertFalse(doc[0].get_images())
                b=fixed_q[0]['write_box'];y=(b[1]+b[3])/2
                r=doc[0].get_drawings()[0]['rect']
                self.assertAlmostEqual((r.y1+r.y0)/2/doc[0].rect.height,y,places=4)

    @unittest.skipUnless(os.environ.get('GRADEDESK_PROJECT10_PRINT'),'需要项目10打印反馈副本')
    def test_project10_paper_scale_and_ten_migrated_without_api(self):
        p=load_project(Path(os.environ['GRADEDESK_PROJECT10_PRINT']))
        # The original electronic PDF is not attached. The already stored clean
        # image exercises the exact reported geometry mismatch without student data in the fixture.
        src=p['blank']
        pages=build_templates(src,student_reference_scans(p['submissions'][0],1),student_reference=True)
        _,runs,failed=migrate_student_reference(p,pages,[195,270])
        self.assertEqual((len(runs),failed),(10,0))
        for run in runs:
            old=next(r for r in p['runs'] if r['submission']==run['submission'] and r['revision']==p['revision'])
            keys=('id','verdict','transcription','reviewed')
            self.assertEqual([[r[k] for k in keys] for r in run['results']],
                             [[r[k] for k in keys] for r in old['results']])
