import os
import unittest
from pathlib import Path
from unittest.mock import patch

from core.project_store import load_project
from core.auto_review import review_plan
from core.choices import has_choice_rubric
from core.pipeline import grade_template
from core.review_cleanup import repair_saved_review
from core.scan_alignment import prepare_submission, register_print_tiles


class ReviewRoutingTests(unittest.TestCase):
    def test_clear_incorrect_choice_only_reviews_with_a_specific_risk(self):
        q=dict(id='x',group='选择最佳答案',type='情景交际',pdf_geometry_kind='parentheses',
               answer='A',confirmed=True,write_box=[.1,.1,.2,.2])
        row=dict(id='x',transcription='B',ink_state='ink',ink_bbox=q['write_box'],
                 mark_box=q['write_box'],verdict='incorrect')
        self.assertTrue(has_choice_rubric(q))
        self.assertFalse(has_choice_rubric(dict(q,group='多项选择')))
        self.assertEqual(review_plan([row],[q],guarded=True),{})
        self.assertIn('x',review_plan([dict(row,crop_suspect=True)],[q],guarded=True))
        self.assertIn('x',review_plan([dict(row,uncertain=True)],[q],guarded=True))

    def test_only_a_confirmed_option_rubric_routes_to_official_choice_reader(self):
        from core.grading_modes import FLASH_URL,choice_profile
        q=dict(type='阅读理解-表格补全',answer='C',confirmed=True,rubric='选C得满分，错选不得分。')
        grader={'_grading_mode':'fast','url':FLASH_URL,'model':'qwen3.8-flash'}
        self.assertTrue(has_choice_rubric(q))
        self.assertFalse(has_choice_rubric(dict(q,rubric='选D得满分，错选不得分。')))
        self.assertFalse(has_choice_rubric(dict(q,rubric='写出字母 C')))
        self.assertTrue(choice_profile(grader,{'url':FLASH_URL},[q])['_parallel_choice_pages'])
        self.assertIs(choice_profile(grader,{'url':'relay'},[q]),grader)
        self.assertIs(choice_profile(grader,{'url':FLASH_URL},[dict(q,confirmed=False)]),grader)

    def test_matching_text_alone_cannot_resolve_two_candidate_locations(self):
        from core.dual_review import _merge,pending_ties
        q=dict(id='x',write_box=[.1,.1,.2,.2])
        row=dict(id='x',other_choice_box=q['write_box'],transcription='A',verdict='correct',
                 ink_bbox=q['write_box'],mark_box=q['write_box'])
        merged,state=_merge(row,row,q)
        self.assertEqual(state,'uncertain')
        self.assertEqual(merged['verdict'],'needs_review')
        run={'results':[merged],'dual_review':{'items':{'x':{'state':state,'first':row,'second':row}}}}
        self.assertEqual(pending_ties(run,[q],{}),{})

    def test_a_single_revision_label_does_not_clear_competing_ink(self):
        from core.dual_review import _merge
        ink=[.12,.1,.15,.15]
        row=dict(id='x',transcription='B',verdict='correct',mark_box=ink,ink_bbox=ink,
                 other_choice_box=ink,is_blank=False,uncertain=False)
        kept=dict(row,revision_state='replaced',final_answer_bbox=ink,verified_crossed_box=[.2,.1,.24,.16])
        self.assertEqual(_merge(row,kept,{})[1],'uncertain')
        self.assertEqual(_merge(dict(row,revision_state='ambiguous'),kept,{})[1],'uncertain')
        self.assertEqual(_merge(dict(row,transcription='A'),kept,{})[1],'uncertain')

    def test_teacher_decision_is_preserved_on_load(self):
        q=dict(id='x',type='选择',answer='A',confirmed=True,write_box=[.1,.1,.2,.2])
        row=dict(id='x',transcription='B',ink_state='ink',ink_bbox=q['write_box'],
                 mark_box=q['write_box'],verdict='incorrect')
        held=dict(row,reviewed=True,teacher_verdict=True,verdict='needs_review',
                  reason='拟扣分的作答未完成复读，请核对原字迹后判分')
        run=dict(original_results=[row],results=[held],dual_review={'items':{'x':{'state':'missing'}}})
        repair_saved_review(dict(questions=[q],runs=[run]))
        self.assertEqual(held['verdict'],'needs_review')


@unittest.skipUnless(os.environ.get('GRADEDESK_U4_SAMPLE'),'需要本地真实样卷')
class RealChoiceAndAlignmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project=load_project(Path(os.environ['GRADEDESK_U4_SAMPLE']))

    def test_clear_real_choices_need_zero_remote_calls(self):
        p=self.project
        run=next(r for r in p['runs'] if r['submission']==1 and r.get('review_pages'))
        ids={'P1:P1-Q2-1':'B'}  # T/F always uses the original-image morphology reader.
        prepared={int(k):(v,run['registrations'][k].copy()) for k,v in run['review_pages'].items()}
        with patch('core.engine.call_model',side_effect=AssertionError('unexpected remote call')):
            out=grade_template({'_grading_mode':'precise'},p['questions'],p['blank'],p['submissions'][1],
                               (195,270),lambda _:None,only_ids=set(ids),prepared=prepared)
        self.assertEqual({r['id']:r['transcription'] for r in out['results']},ids)
        for r in out['results']:
            self.assertTrue(r['local_choice_ocr'])
            self.assertFalse(r['geometry_review'])
            self.assertNotEqual(r['verdict'],'needs_review')

    def test_real_near_aligned_fronts_recover_but_wrong_side_does_not(self):
        p=self.project
        for index in (6,16):
            pages=prepare_submission(p['blank'],p['submissions'][index],p['questions'])
            self.assertTrue(pages[1][1]['alignment_checked'])
        t=p['blank'][0]
        with self.assertRaises(ValueError):
            register_print_tiles(t.get('clean_reference') or t,p['submissions'][6]['pages'][1])

    def test_off_slot_writing_in_real_fourth_paper_reaches_review(self):
        from core.geometry import decode
        from core.ownership import separate_choice_ink
        p=self.project
        run=next(r for r in p['runs'] if r['submission']==3)
        peers=[q for q in p['questions'] if q['page']==2]
        scan=decode(run['review_pages']['2']);ref=decode(p['blank'][1])
        boxes={q['id']:separate_choice_ink(q,peers,scan,ref) for q in peers}
        for number in (1,2,4,5,6,7,8,9,10):
            self.assertTrue(boxes[f'P2:P2-Q3-{number}'])
        self.assertFalse(boxes['P2:P2-Q3-3'])

    def test_saved_audit_marks_stale_evidence_but_preserves_teacher_decisions(self):
        from copy import deepcopy
        from core.review_cleanup import recheck_saved_choices
        p=self.project
        run=deepcopy(next(r for r in p['runs'] if r['submission']==3))
        rows={r['id']:r for r in run['results']}
        locked=rows['P2:P2-Q3-4'];locked.update(reviewed=True,teacher_verdict=True)
        before=deepcopy(locked)
        recheck_saved_choices(run,p['questions'],p['blank'],[195,270])
        self.assertEqual(locked,before)
        self.assertTrue(rows['P2:P2-Q3-5']['other_choice_box'])
        self.assertEqual(rows['P2:P2-Q3-5']['verdict'],'needs_review')
        self.assertEqual(recheck_saved_choices(run,p['questions'],p['blank'],[195,270]),0)

    def test_printed_parentheses_on_first_paper_are_not_new_answers(self):
        from core.geometry import decode
        from core.ownership import separate_choice_ink
        p=self.project
        run=next(r for r in p['runs'] if r['submission']==0)
        peers=[q for q in p['questions'] if q['page']==2]
        scan=decode(run['review_pages']['2']);ref=decode(p['blank'][1])
        flags=[q['id'] for q in peers if 'Q4-' in q['id'] and separate_choice_ink(q,peers,scan,ref)]
        self.assertLess(len(flags),3)
