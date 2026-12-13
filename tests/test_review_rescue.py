import json
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

import cv2
import numpy as np

from core.project_store import load_project
from core.geometry import decode,encode
from core.layout import place_mark
from core.pipeline import grade_template
from core.review import ReviewPane
from core.review_cleanup import MULTI_NOTE,repair_saved_review
from core.revisions import rewrite_search_window

PAPER=[195,270]


def question(uid,slot):
    return dict(id=uid,page=1,label=uid,type='判断正误',answer='A',confirmed=True,
                prompt='判断下列句子是否正确',rubric='填 A 或 B',pdf_geometry_kind='parentheses',
                choice_slot_box=slot,write_box=slot,pdf_answer_lines=[slot],layout_source='native_pdf_v084')


class ReviewRescueTests(unittest.TestCase):
    def test_manual_click_on_legacy_unplaced_check_with_no_style(self):
        r=dict(id='q',verdict='correct',position_pending=True,mark_box=None)
        del r['position_pending']
        app=SimpleNamespace(paper_size=lambda:PAPER,checkpoint=Mock())
        pane=SimpleNamespace(app=app,selected=r,allowed=lambda:True,offset=lambda:(0,0),select=Mock(),
                             can=SimpleNamespace(focus_set=Mock(),gettags=lambda _:(),canvasx=lambda x:x,canvasy=lambda y:y),
                             w=390,h=540)
        pane.save_edits=lambda *rows:ReviewPane.save_edits(pane,*rows)
        ReviewPane.press(pane,SimpleNamespace(x=117,y=420))
        self.assertTrue(r['check_style'])
        self.assertFalse(r['position_pending'])
        self.assertTrue(r['manual_mark'])
        self.assertAlmostEqual(sum(r['mark_box'][::2])/2,.3)
        app.checkpoint.assert_called_once()
        q=question('q',[.1,.2,.14,.23])
        self.assertTrue(place_mark(dict(id='q',verdict='correct',revision_state='replaced'),q,PAPER)['check_style'])

    def test_warning_clears_only_for_verified_single_slot(self):
        q=question('q',[.215,.20,.25,.23])
        q['auto_layout_note']=MULTI_NOTE
        r=dict(id='q',ink_state='ink',transcription='D',verdict='correct',
               geometry_review=True,mapping_note='墨迹定位；'+MULTI_NOTE,
               ink_bbox=[.223,.204,.236,.224],mark_box=[.216,.203,.241,.224],reviewed=True)
        multi=dict(q,id='two',native_multi_review=True,pdf_answer_lines=[[.1,.2,.16,.23],[.215,.2,.25,.23]])
        bad=dict(r,id='two')
        conflict=dict(r,transcription='D / A')
        project=dict(questions=[q,multi],runs=[dict(revision=1,results=[r,bad,conflict])],revision=1)
        self.assertEqual(repair_saved_review(project),(1,3))
        self.assertTrue(r['reviewed'])
        self.assertFalse(r['geometry_review'])
        self.assertTrue(bad['geometry_review'] and conflict['geometry_review'])

    def test_only_unresolved_answer_gets_wider_second_read(self):
        q=question('q',[.21,.40,.25,.43])
        neighbor=question('neighbor',[.21,.437,.25,.463])
        ref=np.full((540,390,3),255,np.uint8)
        scan=ref.copy()
        cv2.putText(scan,'B',(83,225),cv2.FONT_HERSHEY_SIMPLEX,.5,(0,0,0),2)
        template=dict(encode(ref),pdf_mm=PAPER,paper_reference='physical_blank_v093')
        page=dict(encode(scan),pdf_mm=PAPER)
        result=lambda *rows:(json.dumps({'items':rows}),{})
        calls=[]
        coords=rewrite_search_window(q,[q,neighbor],False)
        rect=[int(coords[0]*390)/390,int(coords[1]*540)/540,
              int(coords[2]*390+.999)/390,int(coords[3]*540+.999)/540]
        def box(p):return [(z-rect[i%2])/(rect[i%2+2]-rect[i%2]) for i,z in enumerate(p)]
        # Place the actual replacement just within the adaptive left extension.
        cv2.putText(scan,'A',(44,224),cv2.FONT_HERSHEY_SIMPLEX,.5,(0,0,0),2)
        page=dict(encode(scan),pdf_mm=PAPER)
        def model(_,prompt,images):
            calls.append([p['name'] for p in images])
            if len(calls)==1:
                return result(dict(id='q',transcription='',revision='cancelled',is_blank=True,uncertain=False),
                              dict(id='neighbor',transcription='A',is_blank=False,uncertain=False))
            self.assertIn('扩大',prompt)
            self.assertGreater(decode(images[0]).shape[1],90)
            return result(dict(id='q',transcription='A',revision='replaced',is_blank=False,uncertain=False,
                final_answer_bbox=box([.111,.392,.146,.419]),crossed_answer_bbox=box([.210,.394,.245,.419])))
        with patch('core.pipeline.prepare_submission',return_value={1:(page,{})}), \
             patch('core.ink.analyze_ink',return_value={'q':dict(ink_state='ink',ink_bbox=[.21,.394,.243,.418])}), \
             patch('core.engine.call_model',side_effect=model):
            run=grade_template({'rewrite_second_look':True},[q,neighbor],[template],{'mapping':[1]},PAPER,lambda _:None)
        self.assertEqual(calls,[['q','neighbor'],['q']])
        r=run['results'][0]
        self.assertEqual(r['verdict'],'correct')
        self.assertFalse(r['position_pending'])
        self.assertLess(r['mark_box'][2],.21)

    @unittest.skipUnless(os.environ.get('GRADEDESK_PROJECT10_REVIEW'),'需要带审核故障的项目10副本')
    def test_real_project_repairs_crashing_row_and_stale_hints_without_mark_changes(self):
        p=load_project(Path(os.environ['GRADEDESK_PROJECT10_REVIEW']))
        before=[(r['verdict'],r.get('reviewed'),r.get('mark_box'))
                for run in p['runs'] for r in run['results']]
        fixed,styles=repair_saved_review(p)
        self.assertGreaterEqual(fixed,25)
        self.assertGreaterEqual(styles,10)
        self.assertEqual(before,[(r['verdict'],r.get('reviewed'),r.get('mark_box'))
                                 for run in p['runs'] for r in run['results']])
        qs=p['questions']
        for q in qs[-4:-1]:
            crop=rewrite_search_window(q,qs,False)
            self.assertLessEqual(crop[0],.135)
            self.assertLess(crop[3]-crop[1],.08)
