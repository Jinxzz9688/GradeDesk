import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from core.auto_review import review_plan
from core.choices import choice_key, choice_verdict, has_choice_rubric
from core.dual_review import reconcile_tie
from core.geometry import encode
from core.ink import ink_reference_page
from core.layout import review_issue
from core.pipeline import grade_template
from core.review_cleanup import normalize_question, repair_saved_review
from core.revision_agent import _page_inputs

PAPER = [195, 270]


class ConsensusReviewFixTests(unittest.TestCase):

    def test_student_consensus_supplies_ink_reference_for_pipeline_and_revision_agent(self):
        img = np.full((300, 220, 3), 255, np.uint8)
        clean = encode(img)
        template = dict(clean, student_consensus=True, clean_reference=dict(clean))
        self.assertIs(ink_reference_page(template), template['clean_reference'])
        bare = dict(clean, student_consensus=True)
        self.assertIs(ink_reference_page(bare), bare)

        q = {'id': 'q1', 'page': 1, 'write_box': [0.1, 0.2, 0.3, 0.25]}
        pages = _page_inputs(
            {'review_pages': {'1': clean}, 'registrations': {'1': {'alignment_checked': True}}},
            [q],
            [template],
            None,
            {},
            {1},
        )
        self.assertIn(1, pages)

    def test_single_letter_choice_rubrics_recognized_without_false_positives(self):
        cases = [
            dict(type='语音辨析', group='一、判断发音', answer='B', confirmed=True,
                 rubric='grow/show中ow发/əʊ/，down中ow发/aʊ/，不同选B。'),
            dict(type='语音辨析', group='一、判断发音', answer='A', confirmed=True,
                 rubric='三词中ow均发/aʊ/，相同选A。'),
            dict(type='逻辑推理', group='二、单项选择', answer='A', confirmed=True,
                 rubric='重的一端下沉，轻的一端上升。'),
            dict(type='信息检索', group='二、单项选择', answer='C', confirmed=True,
                 rubric='飞机(plane)使旅行更快，符合语境。'),
            dict(type='补全对话', group='四、从所给的句子中选出合适的完成对话', answer='E', confirmed=True,
                 rubric='选对字母得满分。选项E符合语境。'),
            dict(type='匹配题', group='五、阅读短文，根据人们的需求给他们推荐合适的产品', answer='C', confirmed=True,
                 rubric='选对字母得满分。C项折叠太阳能板适合户外供电。'),
        ]
        for idx, q in enumerate(cases):
            q = {'id': f'c{idx}', **q}
            self.assertEqual(choice_key(q), q['answer'], q)
            self.assertTrue(has_choice_rubric(q), q)
            v = choice_verdict(q, {'transcription': 'D', 'uncertain': False})
            self.assertEqual(v['verdict'], 'correct' if q['answer'] == 'D' else 'incorrect')

        rejects = [
            dict(type='补全对话', answer='E', confirmed=True, rubric='写出完整句子或选E均可。'),
            dict(type='匹配题', answer='C', confirmed=True, rubric='连线匹配C项。'),
            dict(type='逻辑推理', group='二、多项选择', answer='A', confirmed=True, rubric='选A。'),
            dict(type='补全对话', answer='B', confirmed=True, rubric='选D得满分。'),
        ]
        for q in rejects:
            self.assertIsNone(choice_key(q), q)

    def test_missing_revision_expert_does_not_block_dual_review(self):
        q = dict(id='q1', page=1, type='语法单选', answer='C', confirmed=True,
                 write_box=[0.1, 0.2, 0.2, 0.25], layout_source='manual')
        row = dict(id='q1', page=1, transcription='B', verdict='needs_review',
                   revision_state='replaced', revision_expert='missing',
                   geometry_review=True, position_pending=True)
        plan = review_plan([row], [q], independent=True, guarded=True)
        self.assertIn('q1', plan)

    def test_reconcile_tie_resolves_when_all_three_agree_nonblank_incorrect(self):
        box = [0.2, 0.2, 0.3, 0.25]
        def mk(text, verdict='incorrect', **kw):
            base = dict(id='x', transcription=text, verdict=verdict, reason='不符',
                        mark_box=box, answer_bbox=box, is_blank=False, uncertain=False)
            base.update(kw)
            return base

        current = mk('F', 'needs_review')
        first_wrong = mk('F', 'incorrect')
        second_wrong = mk('E', 'incorrect')
        third_wrong = mk('E', 'incorrect')
        settled, state = reconcile_tie(current, first_wrong, second_wrong, third_wrong, {})
        self.assertEqual((settled['verdict'], state), ('incorrect', 'resolved'))
        self.assertEqual(settled['transcription'], 'E')

        # Hold if first reader thought it was correct; resolve if first was blank and p2+p3 agreed wrong
        _, state_correct = reconcile_tie(current, mk('A', 'correct'), second_wrong, third_wrong, {})
        self.assertEqual(state_correct, 'uncertain')
        settled_blank, state_blank = reconcile_tie(current, mk('', 'incorrect', is_blank=True), second_wrong, third_wrong, {})
        self.assertEqual((settled_blank['verdict'], state_blank), ('incorrect', 'resolved'))

    def test_pipeline_consensus_manual_question_and_blank_choice_no_false_geometry_review(self):
        ref = np.full((600, 440, 3), 255, np.uint8)
        cv2.line(ref, (120, 380), (240, 380), (30, 30, 30), 2)
        scan = ref.copy()
        template = dict(encode(ref), pdf_mm=PAPER, student_consensus=True)
        template['clean_reference'] = dict(template)
        student_page = dict(encode(scan), pdf_mm=PAPER)

        q_spell = dict(
            id='q_spell', page=1, label='1', type='词形转换', prompt='1. ____',
            answer='are', rubric='填are', confirmed=True,
            write_box=[0.27, 0.60, 0.55, 0.64], layout_source='manual',
            layout_confirmed=True, auto_layout_note='未确定答题空间，沿用AI候选区域，需检查',
        )
        q_choice = dict(
            id='q_choice', page=1, label='2', type='语音辨析', group='一、判断发音',
            prompt='2. grow show down', answer='B', rubric='不同选B。', confirmed=True,
            write_box=[0.12, 0.20, 0.18, 0.23], layout_source='ocr_parentheses_v096',
            layout_confirmed=True,
        )

        def fake_model(config, prompt, images):
            if 'q_spell' in prompt:
                return json.dumps({'items': [
                    {'id': 'q_spell', 'literal_chars': [], 'transcription': '', 'uncertain': False, 'is_blank': True, 'answer_bbox': None, 'note': ''}
                ]}), {}
            return json.dumps({'items': [
                {'id': 'q_choice', 'transcription': '', 'uncertain': False, 'is_blank': True, 'answer_bbox': None, 'note': '空白'}
            ]}), {}

        with patch('core.pipeline.prepare_submission', return_value={1: (student_page, {'alignment_checked': True})}), \
             patch('core.engine.call_model', side_effect=fake_model):
            run = grade_template(
                {'_grading_mode': 'fast'},
                [q_spell, q_choice],
                [template],
                {'mapping': [1], 'pages': [student_page]},
                PAPER,
                lambda _: None,
            )
        by_id = {r['id']: r for r in run['results']}
        self.assertEqual(by_id['q_spell']['verdict'], 'incorrect')
        self.assertTrue(by_id['q_spell']['is_blank'])
        self.assertFalse(review_issue(by_id['q_spell']))
        self.assertEqual(by_id['q_choice']['verdict'], 'incorrect')
        self.assertTrue(by_id['q_choice']['is_blank'])
        self.assertFalse(review_issue(by_id['q_choice']))

    def test_repair_saved_review_cleans_stale_manual_layout_and_preserves_conflicts(self):
        box = [0.3, 0.6, 0.4, 0.64]
        q_ok = dict(
            id='q1', page=1, label='1', type='词形转换', answer='are', confirmed=True,
            write_box=box, layout_source='manual', layout_confirmed=True,
            auto_layout_note='未确定答题空间，沿用AI候选区域，需检查',
        )
        q_conflict = dict(q_ok, id='q2', answer='worked')
        r_ok = dict(
            id='q1', page=1, transcription='are', verdict='correct', reason='逐字母核对一致',
            is_blank=False, uncertain=False, geometry_review=True, position_pending=False,
            mark_box=box, answer_bbox=box, mapping_note='未确定答题空间，沿用AI候选区域，需检查',
            reviewed=False,
        )
        r_conflict = dict(
            id='q2', page=1, transcription='work', verdict='needs_review',
            reason='双模型不一致', is_blank=False, uncertain=False, geometry_review=True,
            position_pending=False, mark_box=box, answer_bbox=box,
            mapping_note='未确定答题空间，沿用AI候选区域，需检查', reviewed=False,
        )
        project = dict(
            revision=1,
            questions=[q_ok, q_conflict],
            blank=[],
            runs=[dict(
                revision=1,
                coordinate_space='template',
                results=[r_ok, r_conflict],
                original_results=[dict(r_ok), dict(r_conflict)],
                dual_review={'items': {
                    'q1': {'state': 'uncertain', 'first': dict(r_ok), 'second': dict(r_ok)},
                    'q2': {'state': 'conflict', 'first': dict(r_conflict, verdict='incorrect'),
                           'second': dict(r_conflict, transcription='worked', verdict='correct')},
                }},
                auto_review_summary={'remaining': 2},
            )],
        )
        fixed, _ = repair_saved_review(project)
        self.assertGreaterEqual(fixed, 1)
        self.assertNotIn('auto_layout_note', q_ok)
        self.assertFalse(r_ok['geometry_review'])
        self.assertFalse(review_issue(r_ok))
        self.assertEqual(project['runs'][0]['dual_review']['items']['q1']['state'], 'agreed')
        self.assertEqual(r_conflict['verdict'], 'needs_review')
        self.assertTrue(review_issue(r_conflict))
        self.assertEqual(project['runs'][0]['auto_review_summary']['remaining'], 1)

    def test_checked_revision_snaps_drifted_box_to_uncrossed_ink_and_uses_answer_bbox_fallback(self):
        from core.revisions import checked_revision
        ref = np.full((600, 500, 3), 255, np.uint8)
        cv2.line(ref, (180, 210), (260, 210), (30, 30, 30), 2)
        scan = ref.copy()
        # Crossed-out letter inside write_box [0.36..0.52]
        cv2.putText(scan, 'D', (200, 204), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (10, 10, 10), 2)
        cv2.line(scan, (196, 195), (226, 200), (10, 10, 10), 2)
        # Clean new letter 'E' to the right at x ~ 280..305 (0.56..0.61)
        cv2.putText(scan, 'E', (282, 204), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (10, 10, 10), 2)
        q = dict(id='q1', page=1, write_box=[0.36, 0.31, 0.52, 0.36], layout_source='manual', confirmed=True)
        rect = [0.30, 0.27, 0.90, 0.42]
        # VLM drifted right into blank space (page x ~ 0.64..0.70) and only returned answer_bbox
        reading = dict(
            id='q1', revision='replaced', transcription='E', uncertain=False, is_blank=False,
            answer_bbox=[(0.64 - rect[0]) / (rect[2] - rect[0]), (0.315 - rect[1]) / (rect[3] - rect[1]),
                         (0.70 - rect[0]) / (rect[2] - rect[0]), (0.355 - rect[1]) / (rect[3] - rect[1])],
        )
        kind, box = checked_revision(reading, q, [q], rect, scan, ref)
        self.assertEqual(kind, 'replaced')
        self.assertIsNotNone(box)
        # Snapped box lands on the clean 'E' (x around 0.56..0.61), not crossed-out 'D'
        self.assertGreater(box[0], 0.54)
        self.assertLess(box[2], 0.64)

    def test_guided_consensus_auto_widens_cancelled_rewrite_on_first_pass(self):
        ref = np.full((600, 440, 3), 255, np.uint8)
        scan = ref.copy()
        cv2.putText(scan, 'B', (58, 224), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (10, 10, 10), 2)
        template = dict(encode(ref), pdf_mm=PAPER, student_consensus=True)
        template['clean_reference'] = dict(template)
        student_page = dict(encode(scan), pdf_mm=PAPER)
        q = dict(
            id='q1', page=1, label='1', type='语法单选', prompt='1. ____',
            answer='B', rubric='选B', confirmed=True,
            write_box=[0.22, 0.35, 0.30, 0.39], choice_slot_box=[0.22, 0.35, 0.30, 0.39],
            layout_source='ocr_parentheses_v096', layout_confirmed=True,
        )
        calls = []
        def fake_model(config, prompt, images):
            calls.append(prompt)
            if len(calls) == 1:
                return json.dumps({'items': [
                    {'id': 'q1', 'transcription': '', 'revision': 'cancelled', 'is_blank': True, 'uncertain': False, 'answer_bbox': None, 'note': '划掉'}
                ]}), {}
            return json.dumps({'items': [
                {'id': 'q1', 'transcription': 'B', 'revision': 'replaced', 'is_blank': False, 'uncertain': False,
                 'final_answer_bbox': [0.22, 0.35, 0.36, 0.65], 'note': '左侧新写了B'}
            ]}), {}

        with patch('core.pipeline.prepare_submission', return_value={1: (student_page, {'alignment_checked': True})}), \
             patch('core.engine.call_model', side_effect=fake_model):
            run = grade_template(
                {'_grading_mode': 'fast'},
                [q],
                [template],
                {'mapping': [1], 'pages': [student_page]},
                PAPER,
                lambda _: None,
            )
        self.assertEqual(len(calls), 2)
        r = run['results'][0]
        self.assertEqual(r['transcription'], 'B')
        self.assertEqual(r['verdict'], 'correct')


    def test_sharp_consensus_preserves_thin_lines_under_subpixel_local_jitter(self):
        from core.teacher_layout import synthesize_virtual_blank
        from core.answer_sources import clean_background
        base = np.full((600, 500, 3), 248, np.uint8)
        # Draw textured printed text grid so local alignment has ample anchors + thin 2px underline
        for row in range(60, 560, 50):
            cv2.putText(base, f'{row}. Sample printed text line', (40, row),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (20, 20, 20), 1, cv2.LINE_AA)
        cv2.line(base, (180, 330), (320, 330), (35, 35, 35), 2)
        pages = []
        shifts = [(0, 0), (2, 1), (-2, 1), (1, -2), (-1, -1), (2, -1), (-2, 0)]
        for i, (dx, dy) in enumerate(shifts):
            M = np.float32([[1, 0, dx], [0, 1, dy]])
            im = cv2.warpAffine(base, M, (500, 600), borderValue=(248, 248, 248))
            # Different student handwriting above the underline on each scan
            cv2.putText(im, chr(65 + i), (200 + i * 16, 322),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, (25, 25, 25), 2)
            pages.append(im)
        synth = clean_background(synthesize_virtual_blank(pages))
        # Thin 2px underline must remain dark and unbroken, while student letters are erased.
        self.assertLess(int(synth[330, 250, 0]), 90)
        self.assertGreater(int(synth[312:324, 195:320].min()), 210)

    def test_worksheet_rows_merged_inline_blank_and_tight_number_bbox(self):
        from core.worksheet_rows import locate_rows
        img = np.full((1000, 800, 3), 255, np.uint8)
        # Heading and 3 numbered inline blanks (2nd line merged with trailing text)
        for i, (y, num_x, line_x0, line_x1) in enumerate([
            (220, 180, 210, 290),
            (320, 260, 290, 370),
            (420, 200, 230, 310),
        ], 1):
            cv2.putText(img, f'{i}.', (num_x, y), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (20, 20, 20), 2)
            cv2.line(img, (line_x0, y + 3), (line_x1, y + 3), (30, 30, 30), 2)
        page = dict(encode(img), answer_mode='ai')
        rows = [
            {'text': '三、词形填空', 'score': 0.99, 'box': [0.10, 0.14, 0.40, 0.17]},
            {'text': 'There 1.', 'score': 0.99, 'box': [0.12, 0.20, 0.26, 0.225]},
            {'text': 'It is a flying 2. (machine). There is a camera in it.', 'score': 0.98, 'box': [0.12, 0.30, 0.88, 0.325]},
            {'text': 'We can recycle 3.', 'score': 0.99, 'box': [0.12, 0.40, 0.29, 0.425]},
        ]
        qs = [dict(id=f'q{i}', page=1, group='三、词形填空', label=str(i)) for i in (1, 2, 3)]
        locate_rows(qs, page, rows)
        for q, (num_x, line_x0, line_x1) in zip(qs, [(180, 210, 290), (260, 290, 370), (200, 230, 310)]):
            self.assertEqual(q['layout_source'], 'ocr_print_anchor_v095')
            self.assertAlmostEqual(q['write_box'][0], line_x0 / 800, delta=0.015)
            self.assertAlmostEqual(q['write_box'][2], line_x1 / 800, delta=0.015)
            nb = q.get('number_bbox')
            self.assertIsNotNone(nb, q)
            self.assertLess(nb[2], q['write_box'][0] + 0.004)
            self.assertAlmostEqual(nb[0], num_x / 800, delta=0.015)

    def test_vision_layout_reconcile_imports_json_and_uncontested_output_needs_no_reconfirm(self):
        from core.layout import output_issue
        from core.vision_layout import reconcile
        row = dict(id='q1', page=1, verdict='correct', reviewed=False,
                   position_pending=False, geometry_review=False, mark_box=[0.2, 0.2, 0.24, 0.24])
        self.assertIsNone(output_issue(row))

        img = np.full((300, 220, 3), 255, np.uint8)
        qs = [dict(id='P1:Q1-1', page=1, group='一、选择', label='1')]
        work = ({'model': 'qwen3.8-flash'}, {1: (img, {(1, 1): [0.12, 0.20, 0.18, 0.24]})})
        with patch('core.vision_layout._call', return_value={'approved': [1]}) as mock_call:
            summary = reconcile(qs, work, lambda r: None, lambda s: None)
        mock_call.assert_not_called()
        self.assertEqual(qs[0]['layout_source'], 'qwen4_direct')
        self.assertIn('原框 1', summary)



if __name__ == '__main__':
    unittest.main()
