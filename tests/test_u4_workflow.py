import copy
import json
import os
import queue
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import fitz
import numpy as np

from core.answers import fill_missing_answers
from core.auto_layout import auto_layout
from core.ink import analyze_ink
from core.layout import place_mark
from core.pdf_reference import apply_native_pages, expand_native_read_regions, extract_fields
from core.revisions import checked_revision, revision_window, rewrite_search_window


class PrintedQuestionTests(unittest.TestCase):
    def test_bare_number_and_wrong_field_ids_do_not_shift_next_rows(self):
        with fitz.open() as doc:
            page = doc.new_page()
            for y, row in [(110, '2. _______'), (140, '3_______'), (177, '4. _______')]:
                page.insert_text((60, y), row)
            fields = extract_fields(page)
            self.assertEqual([f['label'] for f in fields], ['2', '3', '4'])
            for f in fields:
                f['section'] = '一、填空'
            ref = dict(native_fields=fields, native_size=[page.rect.width, page.rect.height],
                       native_coordinate_policy=True)
            q = dict(id='Q1-3', label='3', group='第一大题', page=1, prompt='',
                     answer='third', confirmed=True, field_id=fields[-1]['field_id'], field_slot=1)
            next_q = dict(q, id='Q1-4', label='4', answer='fourth', field_id='F9999')
            located = apply_native_pages([q, next_q], [ref])
            self.assertEqual([r['field_id'] for r in located], [f['field_id'] for f in fields[1:]])
            self.assertEqual([r['answer'] for r in located], ['third', 'fourth'])
            self.assertTrue(all(r['confirmed'] for r in located))
            unsafe = apply_native_pages([q], [dict(ref, native_fields=fields[::2])])
            self.assertTrue(unsafe[0]['native_binding_conflict'])

    @unittest.skipUnless(os.environ.get('GRADEDESK_U4_SAMPLE'), '需要本地 U4 Extend 原项目')
    def test_original_u4_all_printed_slots_and_unchanged_answers(self):
        from core.project_store import load_project

        project = load_project(Path(os.environ['GRADEDESK_U4_SAMPLE']))
        original = copy.deepcopy(project['questions'])
        located, report = auto_layout(project['questions'], project['blank'])
        self.assertEqual([r['local'] for r in report], [9, 15])
        for row, old in zip(located, original, strict=True):
            for key in ('id', 'label', 'answer', 'rubric', 'confirmed', 'needs_context'):
                self.assertEqual(row.get(key), old.get(key))
            self.assertFalse(row.get('native_binding_conflict'))
        self.assertEqual(len({(r['page'], r['field_id'], r.get('field_slot')) for r in located}), 24)
        for i, expected_y in [(2, .229), (3, .252), (4, .431)]:
            self.assertAlmostEqual(located[i]['number_bbox'][1], expected_y, delta=.007)
            self.assertAlmostEqual(located[i]['write_box'][1], expected_y, delta=.020)
        self.assertEqual(project['questions'], original)


class LeftRewriteTests(unittest.TestCase):
    def test_window_local_ink_and_mark_see_left_rewrite(self):
        q = dict(id='Q1-3', page=1, write_box=[.40, .20, .56, .25], layout_source='native_pdf_v084')
        other = dict(q, id='Q2-3', write_box=[.19, .20, .31, .25])
        peer_other_page = dict(other, id='Q3-3', page=2, write_box=[.34, .20, .395, .25])
        peers = [q, other, peer_other_page]
        expand_native_read_regions(peers)
        self.assertAlmostEqual(q['read_region'][0], .355)
        self.assertAlmostEqual(other['read_region'][2], .355)
        base = q['write_box']
        regular = revision_window(q, {}, base, False, peers)
        search = rewrite_search_window(q, peers, True)
        self.assertAlmostEqual(regular[0], .355)
        self.assertAlmostEqual(search[0], .355)
        table = dict(q, answer_slot=1)
        self.assertEqual(rewrite_search_window(table, peers, True)[0::2], base[0::2])

        reference = np.full((800, 1000, 3), 255, np.uint8)
        student = reference.copy()
        cv2.putText(student, 'go', (362, 191), cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 0, 0), 2)
        cv2.putText(student, 'was', (430, 191), cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 0, 0), 2)
        cv2.line(student, (427, 184), (480, 185), (0, 0, 0), 2)
        ink = analyze_ink(reference, student, [q, other])
        self.assertLess(ink[q['id']]['ink_bbox'][0], .38)
        self.assertIsNone(ink[other['id']]['ink_bbox'])
        result = dict(transcription='go', revision='replaced',
                      final_answer_bbox=[.361, .216, .396, .248], crossed_answer_bbox=[.427, .216, .482, .248])
        _, final = checked_revision(result, q, peers, [0, 0, 1, 1], student, reference)
        self.assertEqual(final, result['final_answer_bbox'])
        row = dict(id=q['id'], verdict='incorrect', answer_bbox=final, ink_bbox=final, final_answer_bbox=final)
        place_mark(row, q, (195, 270))
        self.assertLess((row['mark_box'][0]+row['mark_box'][2])/2, base[0])
        self.assertIsNone(checked_revision(result, table, peers, [0, 0, 1, 1], student, reference)[1])


class AnswerSupplementTests(unittest.TestCase):
    def test_selected_pending_ids_only_and_reference_fields_only(self):
        q = dict(id='Q1-1', answer='', rubric='', needs_context=True, bbox=[.1, .1, .2, .2])
        other = dict(q, id='Q1-2', answer='kept', rubric='kept', needs_context=False, confirmed=True)
        pages = [{'tag': '补充资料1（不是题目）'}]
        item = dict(id=q['id'], needs_context=False, answer='third', rubric='acceptable synonym',
                    bbox=[0, 0, 1, 1], confirmed=True, evidence_pages=[pages[0]['tag'], 'invented'])
        record = Mock()
        with patch('core.answers.engine.call_model', return_value=(json.dumps({'items': [item]}), {})) as call:
            out = fill_missing_answers({}, pages, [q, other], record)
        self.assertEqual(call.call_count, 1)
        self.assertIn(q['id'], call.call_args.args[1])
        self.assertNotIn(other['id'], call.call_args.args[1])
        self.assertEqual(out, {q['id']: dict(answer='third', rubric='acceptable synonym', needs_context=False,
                                           confirmed=False, context_note='', evidence_pages=[pages[0]['tag']])})
        self.assertEqual(q['answer'], '')
        record.assert_called_once()
        for entries in ([item, item], [item, dict(item, id=other['id'])]):
            with patch('core.answers.engine.call_model', return_value=(json.dumps({'items': entries}), {})):
                with self.assertRaisesRegex(ValueError, '现有答案保持原样'):
                    fill_missing_answers({}, pages, [q], Mock())



