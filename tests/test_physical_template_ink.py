import json
import unittest
from unittest.mock import patch

import cv2
import fitz
import numpy as np

from core.engine import pdf_pages
from core.geometry import decode, encode
from core.ink import analyze_ink
from core.pdf_reference import apply_native_pages, extract_fields, fit_reference, map_pdf_box
from core.pipeline import grade_template
from core.reference_pair import build_templates


PAPER=[195,270]
A4=[210,297]
W,H=1106,1531


def make_pdf():
    # Construct a genuinely vector/text A4 worksheet, not a screenshot.
    d=fitz.open()
    p=d.new_page(width=210*72/25.4,height=297*72/25.4)
    p.insert_text((45,78),'1. Select (     ) for the first answer.')
    p.insert_text((45,118),'2. Finish ______ and ______.')
    p.insert_text((45,173),'3. Write one word')
    p.draw_line((167,174),(271,174),width=.6)
    for y in (224,250,276,302):
        p.draw_line((65,y),(509,y),width=.6)
    for x in (65,186,333,509):
        p.draw_line((x,224),(x,302),width=.6)
    for x,text in ((77,'Base'),(209,'Comparative'),(356,'Superlative')):
        p.insert_text((x,241),text)
    p.insert_text((84,267),'bright')
    p.insert_text((84,293),'gentle')
    for i in range(13):
        p.insert_text((45+(i%3)*19,337+i*34),
                      f'{4+i}. Read the following example sentence with varied words {21+i*9}.')
        p.insert_text((290+(i%2)*14,352+i*34),'________________')
    return d


class NativePhysicalTemplateTests(unittest.TestCase):
    def test_reads_inline_parentheses_underlines_paths_and_grid(self):
        with make_pdf() as d:
            fields=extract_fields(d[0])
        numbered={f['label']:f for f in fields if f['kind']=='question'}
        self.assertEqual(numbered['1']['slot_kinds'],['parentheses'])
        self.assertEqual(numbered['2']['slot_kinds'],['underline','underline'])
        self.assertIn('vector_line',numbered['3']['slot_kinds'])
        self.assertLess(numbered['2']['number_bbox'][2],70)
        self.assertLess(numbered['2']['lines'][0][2],numbered['2']['lines'][1][0])
        cells=[f for f in fields if f['kind']=='table_cell']
        self.assertEqual({(f['row_text'],f['column_text']) for f in cells},
                         {('bright','Comparative'),('bright','Superlative'),
                          ('gentle','Comparative'),('gentle','Superlative')})
        self.assertNotEqual(cells[0]['lines'][0][2]-cells[0]['lines'][0][0],
                            cells[1]['lines'][0][2]-cells[1]['lines'][0][0])

    def _exercise_mapping(self,perspective):
        with make_pdf() as d:source=pdf_pages(d.tobytes(),'A4 original')[0]
        original=decode(source);h,w=original.shape[:2]
        if perspective:
            pixels=np.float32([[0,0],[w,0],[w,h],[0,h]])
            target=np.float32([[46,25],[1064,49],[1091,1496],[18,1504]])
            truth=cv2.getPerspectiveTransform(pixels,target)
            physical=cv2.warpPerspective(original,truth,(W,H),borderValue=(255,255,255))
        else:
            truth=np.array([[.862,-.004,47],[.007,.870,24]])
            physical=cv2.warpAffine(original,truth,(W,H),borderValue=(255,255,255))
        scan=encode(physical,'real paper scan');scan['pdf_mm']=PAPER
        page=build_templates([source],[scan])[0]
        self.assertEqual(page['image'],scan['image'])
        self.assertEqual(page['pdf_mm'],PAPER)
        self.assertEqual('homography' in page['source_pdf_registration'],perspective)
        f=next(f for f in source['native_fields'] if f['label']=='2')
        q={'id':'answer','page':1,'label':'2','prompt':'Finish','field_id':f['field_id'],
           'field_slot':2,'bbox':[.01,.01,.02,.02]}
        q=apply_native_pages([q],[page])[0]
        expected=map_pdf_box(f['lines'][1],source['native_size'],truth,[w,h],[W,H],.003)
        np.testing.assert_allclose(q['write_box'],expected,atol=.0038)
        self.assertEqual(q['layout_source'],'native_pdf_v084')
        self.assertGreater(q['write_box'][0],.22)
        self.assertEqual(build_templates([source],[]),[source])
        self.assertEqual(build_templates([],[scan])[0]['paper_reference'],'physical_blank_v093')
        return source,scan,page

    def test_real_affine_mapping_a4_to_16k(self):
        self._exercise_mapping(False)

    def test_real_perspective_mapping_a4_to_16k(self):
        self._exercise_mapping(True)

    def test_wrong_source_or_scan_not_accepted(self):
        page=encode(np.full((H,W,3),255,np.uint8));page['pdf_mm']=A4
        with self.assertRaisesRegex(ValueError,'纸面'):
            build_templates([],[page])
        a=encode(np.full((H,W,3),255,np.uint8))
        b=encode(np.full((H,W,3),243,np.uint8))
        with self.assertRaises(ValueError):
            fit_reference(a,b)


def mock_sheet():
    ref=np.full((H,W,3),255,np.uint8)
    for y in (280,330,380,430):
        cv2.line(ref,(100,y),(940,y),(0,0,0),2)
    for x in (100,410,690,940):
        cv2.line(ref,(x,280),(x,430),(0,0,0),2)
    for n,y in enumerate((318,366,415)):
        cv2.putText(ref,f'Form {n+1}',(128,y),cv2.FONT_HERSHEY_SIMPLEX,.7,(0,0,0),2)
    student=cv2.warpAffine(ref,np.float32([[1,0,1],[0,1,-1]]),(W,H),borderValue=(255,255,255))
    cv2.putText(student,'blue',(455,316),cv2.FONT_HERSHEY_SIMPLEX,.9,(30,55,180),2)
    cv2.putText(student,'ink',(755,315),cv2.FONT_HERSHEY_SIMPLEX,.85,(8,12,12),2)
    # One stray pixel and bright paper tone change should not create an answer.
    student[355,485]=0
    student=np.clip(student.astype(np.int16)-6,0,255).astype(np.uint8)
    def q(id,rect):
        b=[p/s for p,s in zip(rect,(W,H,W,H))]
        return dict(id=id,page=1,label=id,type='填空',prompt=id,answer='blue',rubric='',
                    answer_slot=1,write_box=b,read_padding=[.012,.016])
    qs=[q('left',(414,283,686,327)),q('right',(694,283,936,327)),
        q('blank',(414,333,686,377))]
    return ref,student,qs


class InkTests(unittest.TestCase):
    def test_ink_and_blank_with_registration_residual(self):
        ref,student,qs=mock_sheet()
        r=analyze_ink(ref,student,qs,{'residual_px':1.1})
        self.assertEqual([r[q['id']]['ink_state'] for q in qs],['ink','ink','no_ink'])
        self.assertIsNone(r['blank']['ink_bbox'])
        a,b=r['left']['ink_bbox'],r['right']['ink_bbox']
        self.assertLess(a[2],.53)
        self.assertGreater(b[0],.67)
        self.assertAlmostEqual(a[0]*W,455,delta=5)
        self.assertAlmostEqual(a[3]*H,318,delta=5)

    def test_pencil_and_missing_scan_are_not_silently_blank(self):
        ref,_,qs=mock_sheet()
        student=ref.copy()
        cv2.putText(student,'pencil',(450,315),cv2.FONT_HERSHEY_SIMPLEX,.85,(225,225,225),2)
        self.assertEqual(analyze_ink(ref,student,qs)['left']['ink_state'],'uncertain')
        reg={'matrix':[[1,0,-800],[0,1,0]],'scan_size':[W,H]}
        self.assertEqual(analyze_ink(ref,ref,qs,reg)['blank']['ink_state'],'uncertain')

    def test_review_and_mark_ignore_ai_coords(self):
        ref,student,qs=mock_sheet()
        qs[0]['auto_layout_note']='旧框未核对'
        qs[0]['layout_source']='native_pdf_v084'
        page=encode(ref);page.update(pdf_mm=PAPER,paper_reference='physical_blank_v093')
        scan=encode(student)
        read={'items':[dict(id='left',transcription='blue',uncertain=False,is_blank=False),
                       dict(id='right',transcription='ink',uncertain=False,is_blank=False,answer_bbox=[.01,.01,.02,.02]),
                       dict(id='blank',transcription='',uncertain=False,is_blank=False)]}
        grades={'items':[dict(id='left',verdict='correct',reason='match'),
                         dict(id='right',verdict='incorrect',reason='different'),
                         dict(id='blank',verdict='incorrect',reason='blank')]}
        requests=[]
        def model(config,prompt,pages):
            requests.append(prompt)
            return json.dumps(read if len(requests)==1 else grades),{}
        with patch('core.pdf_reference.register_clean',return_value=(scan,{'mode':'clean_affine','residual_px':1.1})), \
             patch('core.engine.call_model',side_effect=model):
            run=grade_template({},qs,[page],{'mapping':[1],'pages':[scan]},PAPER,lambda r:None)
        a,b,c=run['results']
        self.assertEqual(run['registrations']['1']['ink_status'],'available')
        self.assertIn('唯一例外：["blank"]',requests[0])
        self.assertEqual(a['answer_bbox'],a['ink_bbox'])
        self.assertFalse(a['position_pending'])
        self.assertFalse(a['geometry_review'])
        self.assertFalse(b['geometry_review'])
        self.assertGreater(b['mark_box'][0],.65)
        for i in range(2):
            self.assertAlmostEqual((a['mark_box'][i]+a['mark_box'][i+2])/2,
                                   (a['ink_bbox'][i]+a['ink_bbox'][i+2])/2)
        self.assertTrue(c['is_blank'])
        self.assertGreater(c['mark_box'][0],qs[2]['write_box'][0])
        self.assertLess(c['mark_box'][2],qs[2]['write_box'][2])

    def test_failed_registration_does_not_send_images(self):
        ref,student,qs=mock_sheet()
        page=encode(ref);page.update(pdf_mm=PAPER,paper_reference='physical_blank_v093')
        with patch('core.pdf_reference.register_clean',side_effect=ValueError('test bad fit')), \
             patch('core.geometry.register',side_effect=ValueError('test fallback bad fit')), \
             patch('core.engine.call_model') as call:
            with self.assertRaisesRegex(ValueError,'整份未发送'):
                grade_template({},qs,[page],{'mapping':[1],'pages':[encode(student)]},PAPER,lambda r:None)
            call.assert_not_called()

    def test_outside_window_ink_is_recovered_only_near_owned_question(self):
        from core.answer_location import reading_window
        ref=np.full((H,W,3),255,np.uint8);student=ref.copy()
        a={'id':'a','write_box':[.30,.25,.49,.28],'read_region':[.30,.25,.49,.28],
           'layout_source':'native_pdf_v084'}
        b={'id':'b','write_box':[.30,.31,.49,.34],'read_region':[.30,.31,.49,.34],
           'layout_source':'native_pdf_v084'}
        cv2.putText(student,'x',(int(.503*W),int(.271*H)),cv2.FONT_HERSHEY_SIMPLEX,.8,(0,0,0),2)
        cv2.putText(student,'margin',(int(.78*W),int(.27*H)),cv2.FONT_HERSHEY_SIMPLEX,.8,(0,0,0),2)
        evidence=analyze_ink(ref,student,[a,b]);ink=evidence['a']
        self.assertTrue(ink['ink_recovered'])
        self.assertEqual((ink['ink_state'],evidence['b']['ink_state']),('ink','no_ink'))
        self.assertGreater(ink['ink_bbox'][0],a['write_box'][2])
        self.assertLess(ink['ink_bbox'][2],.54)
        self.assertGreater(reading_window(a,ink)[2],ink['ink_bbox'][2])

    def test_clear_transcription_keeps_verdict_and_provisional_mark_when_diff_misses(self):
        from core.engine import overlay_pdf
        ref,_,qs=mock_sheet()
        page=encode(ref);page.update(pdf_mm=PAPER,paper_reference='physical_blank_v093')
        q=qs[0];local=dict(ink_bbox=None,ink_state='no_ink')
        read={'items':[dict(id=q['id'],transcription='blue',uncertain=False,is_blank=False,
                           answer_bbox=[.2,.4,.4,.6])]}
        grades={'items':[dict(id=q['id'],verdict='correct',reason='match')]}
        with patch('core.pdf_reference.register_clean',return_value=(page,{'mode':'clean_affine'})), \
             patch('core.ink.analyze_ink',return_value={q['id']:local}), \
             patch('core.engine.call_model',side_effect=[(json.dumps(read),{}),(json.dumps(grades),{})]):
            run=grade_template({},[q],[page],{'mapping':[1],'pages':[page]},PAPER,lambda r:None)
        r=run['results'][0]
        self.assertEqual(r['verdict'],'correct')
        self.assertTrue(r['geometry_review'])
        self.assertFalse(r['position_pending'])
        self.assertEqual(r['candidate_source'],'model_aligned')
        r['reviewed']=True
        with self.assertRaisesRegex(ValueError,'位置待确认'):overlay_pdf([r],[1],*PAPER)
        r['geometry_review']=False
        self.assertTrue(overlay_pdf([r],[1],*PAPER).startswith(b'%PDF'))

    def test_local_relocation_leaves_confirmed_positions_untouched(self):
        from core.reposition import relocate_pending
        ref,student,qs=mock_sheet()
        page=encode(ref);page.update(pdf_mm=PAPER,paper_reference='physical_blank_v093')
        for q in qs:q['layout_source']='native_pdf_v084'
        pending=dict(id='left',page=1,verdict='correct',geometry_review=True,position_pending=True,
                     reviewed=False,answer_slot=1,slot_box=qs[0]['write_box'])
        confirmed=dict(id='right',page=1,verdict='incorrect',geometry_review=False,
                       reviewed=True,mark_box=[.7,.19,.76,.21])
        saved=confirmed.copy()
        run={'results':[pending,confirmed],'registrations':{'1':{'mode':'clean_affine','residual_px':1.1}},
             'review_pages':{'1':encode(student)}}
        self.assertEqual(relocate_pending(run,qs,[page],PAPER),(1,1))
        self.assertEqual(saved,confirmed)
        self.assertEqual(pending['verdict'],'correct')
        self.assertFalse(pending['geometry_review'])
        self.assertAlmostEqual(pending['ink_bbox'][0]*W,455,delta=5)

    def test_large_template_drift_reads_full_context_without_trusting_its_coordinates(self):
        ref,student,qs=mock_sheet()
        page=encode(ref);page.update(pdf_mm=PAPER,paper_reference='physical_blank_v093')
        scan=encode(student)
        q=dict(qs[0],write_box=[.4,.56,.6,.6],auto_layout_note='印刷题位未匹配')
        def read(config,prompt,images):
            self.assertEqual(len(images),2)
            self.assertEqual(images[-1]['image'],scan['image'])
            self.assertIn('勿拿错位小图判空白',prompt)
            return json.dumps({'items':[dict(id=q['id'],transcription='blue',uncertain=False,is_blank=False)]}),{}
        grades={'items':[dict(id=q['id'],verdict='correct',reason='match')]}
        with patch('core.pdf_reference.register_clean',return_value=(scan,{'mode':'clean_affine'})), \
             patch('core.engine.call_model',side_effect=lambda *a:read(*a) if a[2] else (json.dumps(grades),{})):
            run=grade_template({},[q],[page],{'mapping':[1],'pages':[scan]},PAPER,lambda r:None)
        r=run['results'][0]
        self.assertEqual((r['verdict'],r['candidate_source']),('correct','printed_anchor'))
        self.assertTrue(r['geometry_review'])

    def test_fixes_shifted_model_box_from_unique_printed_prompt_and_measured_line(self):
        from core.answer_location import fallback_printed_rows
        q={'id':'c','label':'3','prompt':'Translate the following sentence carefully',
           'write_box':[.22,.22,.7,.25],'auto_layout_note':'旧候选'}
        rows=[dict(text='2. Translate the following sentence carefully',score=.97,box=[.1,.32,.42,.34]),
              dict(text='3. Translate the following sentence carefully',score=.97,box=[.1,.52,.42,.54])]
        [result]=fallback_printed_rows([q],rows,[[.1,.364,.8],[.1,.565,.8]])
        self.assertEqual(result['layout_source'],'ocr_print_anchor_v095')
        self.assertGreater(result['write_box'][1],.52)
        self.assertNotIn('auto_layout_note',result)

class MixedEvidenceTests(unittest.TestCase):
    def test_table_id_missing_uses_unique_printed_row_and_column(self):
        with make_pdf() as d:page=pdf_pages(d.tobytes(),'test')[0]
        a,b=apply_native_pages([
            dict(id='a',page=1,label='bright · Comparative',prompt='Give the comparative of bright'),
            dict(id='b',page=1,label='bright · Superlative',prompt='Give the superlative of bright')
        ],[page])
        self.assertLess(a['write_box'][2],b['write_box'][0])
        self.assertTrue(a['answer_slot'] and b['answer_slot'])

    def test_visible_ink_conflicts_with_model_blank(self):
        ref,student,qs=mock_sheet()
        page=encode(ref);page.update(pdf_mm=PAPER,paper_reference='physical_blank_v093')
        scan=encode(student);q=qs[0]
        read={'items':[dict(id=q['id'],transcription='',uncertain=False,is_blank=True)]}
        grades={'items':[dict(id=q['id'],verdict='incorrect',reason='blank')]}
        with patch('core.pdf_reference.register_clean',return_value=(scan,{'mode':'clean_affine','residual_px':1.1})), \
             patch('core.engine.call_model',side_effect=[(json.dumps(read),{}),(json.dumps(grades),{})]):
            run=grade_template({},[q],[page],{'mapping':[1],'pages':[scan]},PAPER,lambda r:None)
        r=run['results'][0]
        self.assertEqual(r['ink_state'],'ink')
        self.assertEqual(r['verdict'],'needs_review')
        self.assertFalse(r['is_blank'])

    def test_boundary_stroke_does_not_get_two_automatic_boxes(self):
        ref,_,qs=mock_sheet();stu=ref.copy()
        cv2.line(stu,(650,308),(734,302),(0,0,0),5)
        # Extend both search regions around the separator, simulating adjacent
        # non-table blanks. The mixed component needs manual ownership.
        for q in qs[:2]:
            q.pop('answer_slot',None)
        evidence=analyze_ink(ref,stu,qs)
        self.assertFalse(all(evidence[k]['ink_state']=='ink' for k in ('left','right')))

    def test_end_to_end_native_16k_position_is_exported(self):
        from core.engine import overlay_pdf
        from core.print_geometry import prepare_print_pdf
        with make_pdf() as d:source=pdf_pages(d.tobytes(),'A4')[0]
        physical=cv2.warpAffine(decode(source),np.array([[.862,-.004,47],[.007,.870,24]]),
                               (W,H),borderValue=(255,255,255))
        scan=encode(physical,'16K');scan['pdf_mm']=PAPER
        template=build_templates([source],[scan])[0]
        fields=[f for f in template['native_fields'] if f.get('row_text')=='bright']
        self.assertEqual(len(fields),2)
        qs=apply_native_pages([
            dict(id=str(i),label=f['column_text'],page=1,type='填空',prompt=f['prompt'],
                 answer='brighter' if i==0 else 'brightest',rubric='拼写',
                 field_id=f['field_id'],field_slot=1) for i,f in enumerate(fields)
        ],[template])
        writing=physical.copy()
        for q in qs:
            b=q['write_box'];x=int((b[0]+.015)*W);y=int((b[3]-.009)*H)
            cv2.putText(writing,'brighter',(x,y),cv2.FONT_HERSHEY_SIMPLEX,.72,(0,0,0),2)
        # Model reply intentionally omits every coordinate.
        moved=cv2.warpAffine(writing,np.float32([[1,0,3],[0,1,-2]]),(W,H),borderValue=(255,255,255))
        reads={'items':[dict(id=q['id'],transcription='brighter',uncertain=False,is_blank=False) for q in qs]}
        grades={'items':[dict(id='0',verdict='correct',reason='ok'),dict(id='1',verdict='incorrect',reason='wrong')] }
        with patch('core.engine.call_model',side_effect=[(json.dumps(reads),{}),(json.dumps(grades),{})]):
            run=grade_template({},qs,[template],{'mapping':[1],'pages':[encode(moved)]},PAPER,lambda r:None)
        results=run['results']
        self.assertEqual([r['ink_state'] for r in results],['ink','ink'])
        self.assertLess(results[0]['mark_box'][2],results[1]['mark_box'][0])
        for r in results:r['reviewed']=True
        with fitz.open(stream=overlay_pdf(results,[1],*PAPER),filetype='pdf') as d:
            prepare_print_pdf(d,PAPER)
            self.assertFalse(d[0].get_images())
            for actual,mm in zip((d[0].rect.width,d[0].rect.height),PAPER):
                self.assertAlmostEqual(actual*25.4/72,mm,places=3)
            self.assertGreater(len(d[0].get_drawings()),2)
