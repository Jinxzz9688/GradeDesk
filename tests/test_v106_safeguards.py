"""Regression checks for crop coverage and independent score/location review."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from core.auto_review import merge_auto_review, review_plan
from core.layout import output_issue
from core.ownership import focused_window
from core.review import ReviewPane
from core.dual_review import _merge
from core.spelling import spelling_spec,spelling_verdict


class SafeguardTests(unittest.TestCase):
    def test_rewrite_margin_survives_neighbor_row_clipping(self):
        q=dict(id='q',write_box=[.2,.4,.4,.42],layout_source='manual')
        peer=dict(id='next',write_box=[.2,.45,.4,.47],layout_source='manual')
        evidence={'q':dict(ink_state='ink',ink_bbox=[.22,.4,.35,.42])}
        crop=focused_window(q,[.18,.38,.58,.49],[q,peer],evidence,keep_rewrite_margin=True)
        self.assertEqual(crop[2],.58)
        self.assertLess(crop[3],peer['write_box'][1])
        # Narrow glyph review remains available when it is explicitly requested.
        tight=focused_window(q,[.18,.38,.58,.49],[q,peer],evidence)
        self.assertLess(tight[2],crop[2])

    def test_score_confirmation_confirms_visible_mark_in_one_click_but_blocks_missing_mark(self):
        for pending in (False,True):
            r=dict(id='q',label='1',verdict='correct',transcription='word',
                   geometry_review=pending,mark_box=[.2,.4,.3,.44])
            pane=SimpleNamespace(selected=r,allowed=lambda:True,blank=Mock(),
                                 trans=Mock(),_is_choice=lambda _:False,select=Mock(),
                                 app=SimpleNamespace(checkpoint=Mock(),status=Mock()),
                                 advance_if_needed=Mock())
            pane.save_edits=lambda *rows:ReviewPane.save_edits(pane,*rows)
            pane.trans.get.return_value='word'
            ReviewPane.quick_verdict(pane,'correct')
            self.assertTrue(r['teacher_verdict'])
            self.assertIsNone(output_issue(r))
            self.assertEqual(pane.advance_if_needed.call_count,1)
        # An unplaced non-blank mark still cannot be approved without a location.
        unplaced=dict(id='q',label='1',verdict='needs_review',transcription='word',
                      position_pending=True,geometry_review=True,mark_box=None)
        pane=SimpleNamespace(selected=unplaced,allowed=lambda:True,blank=Mock(),
                             trans=Mock(),_is_choice=lambda _:False,select=Mock(),
                             app=SimpleNamespace(checkpoint=Mock(),status=Mock(),project={'questions':[]}),
                             advance_if_needed=Mock())
        self.assertTrue(ReviewPane._apply_verdict(pane,unplaced,'correct','word',False))
        self.assertTrue(unplaced['geometry_review'])
        self.assertFalse(unplaced['reviewed'])

    def test_teacher_drag_then_score_confirms_the_adjusted_location(self):
        row=dict(id='q',label='1',verdict='correct',geometry_review=True,mark_box=[.2,.4,.3,.44])
        pane=SimpleNamespace(selected=row,adjusted_position=row,allowed=lambda:True,blank=Mock(),
                             trans=Mock(),_is_choice=lambda _:False,select=Mock(),
                             app=SimpleNamespace(checkpoint=Mock(),status=Mock()),advance_if_needed=Mock())
        pane.save_edits=lambda *rows:ReviewPane.save_edits(pane,*rows)
        pane.trans.get.return_value='word'
        ReviewPane.quick_verdict(pane,'correct')
        self.assertIsNone(output_issue(row))
        pane.advance_if_needed.assert_called_once()

    def test_cancelled_answer_and_location_disagreement_get_wider_read(self):
        qs=[dict(id=k,confirmed=True,type='单词拼写',answer='word',write_box=[.2,.4,.5,.44])
            for k in ('cancel','location','teacher')]
        rows=[dict(id='cancel',verdict='incorrect',revision_state='cancelled',is_blank=True),
              dict(id='location',verdict='correct',geometry_review=True,source_location_conflict=True),
              dict(id='teacher',verdict='incorrect',revision_state='cancelled',teacher_verdict=True)]
        self.assertEqual(review_plan(rows,qs),{'cancel':'rewrite','location':'rewrite'})

    def test_failed_cancellation_review_is_never_silently_passed(self):
        before=dict(id='q',verdict='incorrect',revision_state='cancelled',is_blank=True,transcription='')
        out,n=merge_auto_review([before],[],[],{'q':'rewrite'})
        self.assertEqual(out[0]['verdict'],'needs_review')
        self.assertEqual(n,0)
        self.assertEqual(before['verdict'],'incorrect')

    def test_expanded_read_can_confirm_cancellation(self):
        before=dict(id='q',verdict='incorrect',revision_state='cancelled',is_blank=True,transcription='')
        out,n=merge_auto_review([before],[dict(before)],[],{'q':'rewrite'})
        self.assertEqual(n,1)
        self.assertEqual(out[0]['verdict'],'incorrect')

    def test_same_text_without_new_location_cannot_clear_position_conflict(self):
        b=[.2,.4,.4,.43]
        first=dict(id='q',verdict='correct',transcription='word',geometry_review=True,
                   source_location_conflict=True,ink_bbox=b,mark_box=b)
        second=dict(id='q',verdict='correct',transcription='word',ink_bbox=b,mark_box=b)
        out,n=merge_auto_review([first],[second],[],{'q':'rewrite'})
        self.assertEqual(n,0)
        self.assertTrue(out[0]['geometry_review'])
        dual,state=_merge(first,second,{})
        self.assertEqual(state,'uncertain')
        self.assertTrue(dual['geometry_review'])

    def test_clear_spelling_deduction_is_checked_once_and_teacher_is_protected(self):
        q=dict(id='q',confirmed=True,type='单词拼写',answer='hungry',write_box=[.2,.4,.5,.44])
        r=dict(id='q',verdict='incorrect',transcription='hangry')
        self.assertEqual(review_plan([r],[q]),{'q':'line'})
        self.assertEqual(review_plan([dict(r,auto_review='resolved')],[q]),{})
        self.assertEqual(review_plan([dict(r,teacher_verdict=True)],[q]),{})
        out,n=merge_auto_review([r],[dict(r,transcription='hungry',verdict='correct')],[q],{'q':'line'})
        self.assertEqual(out[0]['verdict'],'needs_review')
        self.assertEqual(out[0]['auto_review'],'conflict')

    def test_missing_or_uncertain_second_read_never_confirms_spelling_deduction(self):
        q=dict(id='q',confirmed=True,type='单词拼写',answer='coldest')
        r=dict(id='q',verdict='incorrect',transcription='oldest')
        for second in ([],[dict(r,verdict='needs_review')]):
            out,n=merge_auto_review([r],second,[q],{'q':'line'})
            self.assertEqual(out[0]['verdict'],'needs_review')
            self.assertEqual(n,0)

    def test_multipart_single_word_response_stays_pending_even_if_uncertain_mismatch(self):
        for uncertain in (False,True):
            q=dict(id='q',confirmed=True,type='单词拼写',answer='hungry')
            r=dict(transcription='st hungry',literal_chars=list('st hungry'),uncertain=uncertain,is_blank=False)
            self.assertEqual(spelling_verdict(q,r,spelling_spec(q),True)['verdict'],'needs_review')
        q=dict(id='q',confirmed=True,type='短语默写',answer='gave up / quit')
        r=dict(transcription='gave up',literal_chars=list('gave up'),uncertain=False,is_blank=False)
        self.assertEqual(spelling_verdict(q,r,spelling_spec(q),True)['verdict'],'correct')

    def test_same_rewritten_word_with_disagreeing_boxes_needs_location_review(self):
        first=dict(id='q',verdict='correct',transcription='push',revision_state='replaced',
                   final_answer_bbox=[.24,.77,.43,.81],ink_bbox=[.24,.77,.43,.81],mark_box=[.24,.77,.43,.81])
        second=dict(first,final_answer_bbox=[.22,.76,.39,.80])
        out,n=merge_auto_review([first],[second],[],{'q':'rewrite'})
        self.assertEqual(n,0)
        self.assertTrue(out[0]['geometry_review'])
        self.assertEqual(out[0]['verdict'],'correct')
        dual,state=_merge(first,second,{})
        self.assertEqual(state,'uncertain')
        self.assertTrue(dual['geometry_review'])
        agreed,n=merge_auto_review([first],[dict(first)],[],{'q':'rewrite'})
        self.assertEqual(n,1)


if __name__=='__main__':unittest.main()
