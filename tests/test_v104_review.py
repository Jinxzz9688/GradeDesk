import json,os,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch

import cv2
import numpy as np

from core.project_store import load_project
from core.geometry import decode,encode
from core.ownership import focused_window,neighbor_owns,choice_location,isolate_short_ink
from core.pipeline import grade_template
from core.pdf_reference import apply_native_pages
from core.spelling import spelling_spec,spelling_verdict
from core.viewer import PageViewer,scanned_sheets


PAPER=[195,270]


class ReviewFixTests(unittest.TestCase):
    def test_pdf_underlined_vocabulary_is_not_second_answer_slot(self):
        q=dict(id='x',page=1,label='2',type='词汇匹配',answer='d',confirmed=True,
               prompt='I am smarter',rubric='选字母')
        pdf=dict(native_size=[1000,1500],native_coordinate_policy=True,native_fields=[
            dict(prompt=q['prompt'],label='2',field_id='f',
                 lines=[[120,400,240,425],[470,400,505,425]],slot_kinds=['underline','parentheses'])])
        out=apply_native_pages([q],[pdf])[0]
        self.assertEqual(out['pdf_geometry_kind'],'parentheses')
        self.assertGreater(out['choice_slot_box'][0],.46)
        self.assertFalse(out.get('native_multi_review'))

    def test_preview_moves_between_sheets_with_reverse_back_pairing(self):
        sheets=scanned_sheets(['f1','f2'],['b2','b1'],True)
        pane=SimpleNamespace(sheets=sheets,sheet_index=0,index=1,can=Mock(),draw=Mock())
        PageViewer.move_sheet(pane,1)
        self.assertEqual((pane.pages,pane.index),(['f2','b2'],1))
        PageViewer.move_sheet(pane,1)
        self.assertEqual(pane.sheet_index,1)

    def test_uncertain_wrong_word_but_not_plausible_target(self):
        q=dict(id='a',confirmed=True,type='单词拼写',answer='pushed')
        spec=spelling_spec(q)
        def score(word,**extra):
            return spelling_verdict(q,dict(transcription=word,literal_chars=list(word),uncertain=True,**extra),spec,True)['verdict']
        self.assertEqual(score('stunborn'),'incorrect')
        self.assertEqual(score('pu?hed'),'needs_review')
        self.assertEqual(score('puched'),'needs_review')
        self.assertEqual(score('stunborn',possible_reading='pushed'),'needs_review')
        self.assertEqual(score('stunborn',revision='in_place'),'needs_review')

    def test_neighbor_word_cannot_replace_current_answer(self):
        q=dict(id='q',label='2',type='单词拼写',answer='bridge',prompt='spell the word',rubric='must match',
               page=1,confirmed=True,write_box=[.30,.48,.52,.505],layout_source='manual')
        prev=dict(q,id='prev',write_box=[.30,.45,.52,.476],answer='smarter')
        ref=np.full((520,376,3),255,np.uint8)
        scan=ref.copy()
        cv2.putText(scan,'bridge',(115,260),cv2.FONT_HERSHEY_SIMPLEX,.45,(10,10,10),1)
        template=dict(encode(ref),paper_reference='physical_blank_v093',pdf_mm=PAPER)
        page=dict(encode(scan),pdf_mm=PAPER)
        ink={'q':dict(ink_state='ink',ink_bbox=[.30,.482,.44,.505]),'prev':dict(ink_state='ink',ink_bbox=[.30,.451,.44,.474])}
        peers=[prev,q]
        self.assertTrue(neighbor_owns([.31,.453,.43,.474],q,peers,ink))
        self.assertGreater(focused_window(q,[.27,.44,.55,.54],peers,ink)[1],.47)
        with patch('core.pipeline.prepare_submission',return_value={1:(page,{})}),patch('core.ink.analyze_ink',return_value=ink), \
             patch('core.engine.call_model',return_value=(json.dumps({'items':[dict(id='q',revision='in_place',
                transcription='br?dge',literal_chars=list('br?dge'),uncertain=True,is_blank=False)]}),{})):
            r=grade_template({},peers,[template],{'mapping':[1]},PAPER,lambda _:None,only_ids={'q'})['results'][0]
        self.assertEqual((r['verdict'],r['transcription']),('needs_review','br?dge'))
        self.assertTrue(r['mark_box'])

    def test_c_shape_gets_an_ink_only_second_read(self):
        q=dict(id='c',label='1',type='词汇匹配',answer='c',prompt='Match',rubric='选字母',
               page=1,confirmed=True,write_box=[.30,.48,.37,.52],layout_source='manual')
        ref=np.full((520,376,3),255,np.uint8)
        cv2.putText(ref,'(  )',(111,265),cv2.FONT_HERSHEY_SIMPLEX,.55,(0,0,0),1)
        scan=ref.copy()
        cv2.ellipse(scan,(126,260),(4,7),0,65,295,(0,0,0),2)
        page=dict(encode(scan),pdf_mm=PAPER)
        template=dict(encode(ref),paper_reference='physical_blank_v093',pdf_mm=PAPER)
        ink={'c':dict(ink_state='ink',ink_bbox=[.318,.483,.351,.518])}
        data=[dict(id='c',transcription='',uncertain=False,is_blank=True),dict(id='c',transcription='c',uncertain=False,is_blank=False)]
        seen=[]
        def model(_,prompt,images):
            seen.extend(images)
            return json.dumps({'items':[data[len(seen)-1]]}),{}
        with patch('core.pipeline.prepare_submission',return_value={1:(page,{})}),patch('core.ink.analyze_ink',return_value=ink), \
             patch('core.engine.call_model',side_effect=model):
            r=grade_template({'rewrite_second_look':True},[q],[template],{'mapping':[1]},PAPER,lambda _:None)['results'][0]
        self.assertEqual(len(seen),2)
        self.assertIn('笔迹复读',seen[1]['tag'])
        self.assertEqual(r['verdict'],'correct')
        self.assertFalse(r['geometry_review'])

    @unittest.skipUnless(os.environ.get('GRADEDESK_PROJECT11'),'需要项目11真实扫描')
    def test_actual_project11_c_and_close_rows(self):
        p=load_project(Path(os.environ['GRADEDESK_PROJECT11']))
        r=next(r for r in reversed(p['runs']) if r['submission']==32)
        qs=p['questions']; byid={q['id']:q for q in qs}
        out={a['id']:a for a in r['original_results']}
        ref=decode(p['blank'][0]);scan=decode(r['review_pages']['1'])
        q1=next(q for q in qs if q['id'].endswith('Q1-1'))
        e=out[q1['id']]
        im=isolate_short_ink(scan,ref,q1['write_box'],e['ink_bbox'])
        self.assertIsNotNone(im)
        self.assertLess(float(np.mean(im<160)),.25)
        q3=next(q for q in qs if q['id'].endswith('Q2-3'))
        prev=next(q for q in qs if q['id'].endswith('Q2-2'))
        self.assertEqual(out[q3['id']]['transcription'],out[prev['id']]['transcription'])
        self.assertTrue(neighbor_owns(out[prev['id']]['ink_bbox'],q3,qs,out))
        q=next(q for q in qs if q['id'].endswith('Q3-1'))
        self.assertIsNotNone(choice_location(q,out[q['id']],out[q['id']],qs,out,scan,ref))
