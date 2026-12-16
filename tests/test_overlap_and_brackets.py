import copy
import json
import unittest
from unittest.mock import patch

import cv2
import fitz
import numpy as np

from core.auto_layout import auto_layout
from core.engine import overlay_pdf,pdf_pages
from core.geometry import encode
from core.ink import analyze_ink
from core.layout import place_mark
from core.pdf_reference import apply_native_pages
from core.pipeline import grade_template
from core.reposition import rebuild_printed_layout,repair_run_preview
from core.row_geometry import tighten_rows

W,H=1106,1531
PAPER=[195,270]


def rect(x,y,u,v):return [x/W,y/H,u/W,v/H]


def q(id,b):return dict(id=id,page=1,label=id,type='判断正误',write_box=rect(*b),
                         prompt='Snow feels cold outside.',answer='B',rubric='依照短文')


class OverlapTests(unittest.TestCase):
    def setUp(self):self.ref=np.full((H,W,3),255,np.uint8)

    def test_winner_with_high_core_overlap_keeps_ink_and_neighbor(self):
        a,b=q('1',(200,300,400,345)),q('2',(200,329,400,374))
        stu=self.ref.copy();cv2.rectangle(stu,(220,316),(230,338),(0,0,0),-1)
        cv2.rectangle(stu,(240,350),(255,371),(0,0,0),-1)
        e=analyze_ink(self.ref,stu,[a,b],{'heldout_p95_px':3.6})
        self.assertEqual([e[i]['ink_state'] for i in ('1','2')],['ink','ink'])
        self.assertAlmostEqual(e['1']['ink_bbox'][3]*H,339,delta=1)
        self.assertAlmostEqual(e['2']['ink_bbox'][1]*H,350,delta=1)

    def test_real_tie_keeps_one_candidate_and_tiny_tie_does_not_pollute_primary(self):
        a,b=q('1',(200,300,400,344)),q('2',(200,330,400,374))
        stu=self.ref.copy();cv2.rectangle(stu,(220,333),(250,341),(0,0,0),-1)
        e=analyze_ink(self.ref,stu,[a,b]);with_ink=[z for z in e.values() if z['ink_bbox']]
        self.assertEqual(len(with_ink),1)
        self.assertEqual(with_ink[0]['ink_review_reason'],'ownership')
        for x in range(260,310,12):cv2.rectangle(stu,(x,305),(x+6,329),(0,0,0),-1)
        cv2.rectangle(stu,(330,348),(351,368),(0,0,0),-1)
        e=analyze_ink(self.ref,stu,[a,b])
        self.assertEqual([e[i]['ink_state'] for i in ('1','2')],['ink','ink'])

    def test_no_ink_uses_visible_anchor_and_truly_unlocated_has_no_fake_center(self):
        row=dict(id='1',label='1',page=1,verdict='incorrect',position_pending=True,ink_bbox=None)
        run=dict(coordinate_space='template',results=[row],registrations={'1':{'ink_status':'available'}})
        repair_run_preview(run,[q('1',(200,300,400,345))],PAPER)
        self.assertFalse(row['position_pending']);self.assertTrue(row['geometry_review'])
        self.assertAlmostEqual((row['mark_box'][0]+row['mark_box'][2])*W/2,300)
        row['reviewed']=True
        with self.assertRaisesRegex(ValueError,'位置待确认'):overlay_pdf([row],[1],*PAPER)
        place_mark(row,{},PAPER)
        self.assertTrue(row['position_pending']);self.assertIsNone(row['mark_box'])

    def test_pipeline_uses_safe_mark_for_decided_ownership_or_confirmed_minor_overlap(self):
        question=q('1',(200,300,400,345));page=encode(self.ref)
        page.update(pdf_mm=PAPER,paper_reference='physical_blank_v093')
        for reason,uncertain,inside,expected in [('minor_overlap',False,True,False),('ownership',False,True,False),
                                                  ('minor_overlap',True,True,True),('minor_overlap',False,False,False)]:
            evidence={'1':dict(ink_bbox=rect(235,311,254,348) if inside else rect(235,345,254,373),
                               ink_state='uncertain',ink_review_reason=reason,ink_core_fraction=.58)}
            replies=[{'items':[dict(id='1',transcription='B',is_blank=False,uncertain=uncertain)]},
                     {'items':[dict(id='1',verdict='correct',reason='match')]}]
            with patch('core.pdf_reference.register_clean',return_value=(page,{'mode':'clean_affine'})), \
                 patch('core.ink.analyze_ink',return_value=evidence), \
                 patch('core.engine.call_model',side_effect=[(json.dumps(v),{}) for v in replies]):
                r=grade_template({},[question],[page],{'mapping':[1],'pages':[page]},PAPER,lambda r:None)['results'][0]
                self.assertEqual(r['geometry_review'],expected)
                self.assertEqual(bool(r.get('template_mark_fallback')),reason=='ownership' or (not uncertain and not inside))
                self.assertFalse(r['position_pending'])


class PrintedRowTests(unittest.TestCase):
    def test_pdf_parentheses_before_number_split_across_fragments_and_native_lane(self):
        with fitz.open() as doc:
            p=doc.new_page();p.insert_text((60,80),'(',fontname='helv')
            p.insert_text((79,80),')',fontname='cour')
            p.insert_text((92,80),'1. Snow feels cold outside.')
            p.insert_text((61,110),'2. Birds can make nests.')
            [page]=pdf_pages(doc.tobytes(),'test')
        qs=[q('1',(400,700,500,730)),{**q('2',(400,700,500,730)),'prompt':'Birds can make nests.'}]
        a,b=apply_native_pages(qs,[page]);self.assertEqual(a['pdf_geometry_kind'],'parentheses')
        self.assertLess(a['write_box'][2],a['number_bbox'][0]);self.assertEqual(b['layout_source'],'native_short_lane_v096')
        self.assertGreater(b['write_box'][0],b['prompt_bbox'][2]);self.assertTrue(b['auto_layout_note'])

    def test_scanned_fullwidth_brackets_precede_number_manual_layout_can_be_rebuilt(self):
        a=np.full((H,W,3),255,np.uint8)
        cv2.putText(a,'(    ) 1. Snow feels cold outside.',(170,590),cv2.FONT_HERSHEY_SIMPLEX,.8,(0,0,0),2)
        r=dict(text='（　） 1. Snow feels cold outside.',box=rect(170,570,570,594),score=.99)
        page=encode(a)
        old={**q('1',(600,700,700,750)),'layout_source':'manual','layout_confirmed':True}
        with patch('core.auto_layout.ocr_rows',return_value=[r]):
            self.assertEqual(auto_layout([old],[page])[0][0],old)
            [result]=rebuild_printed_layout([old],[page]);self.assertEqual(result['layout_source'],'ocr_parentheses_v096')
            self.assertLess(result['write_box'][2]*W,244)
            self.assertGreater(result['write_box'][1]*H,550)

    def test_tighten_overlapping_automatic_cores_preserves_read_overlap(self):
        a,b=q('row-1',(200,300,400,345)),q('row-2',(200,329,400,374))
        for i,row in enumerate((a,b)):
            row.update(layout_source='ocr_parentheses_v096',prompt_bbox=rect(200,300+i*29,800,345+i*29),
                       ink_row_y=(322+i*29)/H)
        x,y=tighten_rows(copy.deepcopy([a,b]));self.assertLessEqual(x['write_box'][3],y['write_box'][1]);self.assertGreater(x['read_region'][3],y['read_region'][1])

    def test_connected_bracket_writing_splits_only_at_a_sparse_neck(self):
        ref=np.full((H,W,3),255,np.uint8);stu=ref.copy()
        a,b=q('row-1',(200,300,240,338)),q('row-2',(200,338,240,376))
        for row,y in ((a,319),(b,357)):
            row.update(layout_source='ocr_parentheses_v096',ink_row_y=y/H)
        cv2.rectangle(stu,(209,307),(220,330),(0,0,0),-1)
        cv2.rectangle(stu,(209,346),(220,369),(0,0,0),-1)
        cv2.line(stu,(214,330),(214,346),(0,0,0),1)
        e=analyze_ink(ref,stu,[a,b]);x,y=e['row-1'],e['row-2']
        self.assertEqual((x['ink_state'],y['ink_state']),('ink','ink'))
        self.assertLessEqual(x['ink_bbox'][3],y['ink_bbox'][1])

    def test_canvas_draws_candidate_and_displays_unlocated_notice(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        from core.review import ReviewPane
        page=encode(np.full((60,50,3),255,np.uint8))
        r1={'id':'1','label':'1','verdict':'incorrect'}
        r2={'id':'2','label':'2','verdict':'correct'}
        place_mark(r1,q('1',(200,300,400,345)),PAPER);place_mark(r2,{},PAPER)
        obj=SimpleNamespace(can=MagicMock(),btn_position=MagicMock(),btn_ok=MagicMock(),btn_err=MagicMock(),
                            nav_buttons=[],info=MagicMock(),details=MagicMock(),
                            view_note=MagicMock(),page_label=MagicMock(),pick=MagicMock(),selected=None,
                            run={'registrations':{},'submission':0},page_index=0,sub=lambda:{'pages':[page],'mapping':[1]},
                            rows=lambda:[r1,r2],offset=lambda:(0,0))
        obj.draw_mark=lambda *args:ReviewPane.draw_mark(obj,*args)
        obj.can.winfo_width.return_value=640
        obj.can.winfo_height.return_value=650
        with patch('core.review.ImageTk.PhotoImage'):ReviewPane.draw(obj)
        self.assertEqual(obj.can.create_oval.call_args.kwargs['outline'],'#dd8500')
        self.assertIn('1 题没有位置',obj.can.create_text.call_args.kwargs['text'])
