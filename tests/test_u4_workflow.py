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

from app import App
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

    def test_supplement_preserves_scan_pages_and_other_questions(self):
        selected = dict(id='Q1-1', needs_context=True, write_box=[.1, .1, .2, .2])
        other = dict(id='Q1-2', confirmed=True, answer='keep')
        project = dict(questions=[selected, other], context=[{}], blank=[{}], submissions=[dict(name='scan')])
        before = copy.deepcopy(project)
        app = SimpleNamespace(project=project, locked=lambda:False, qtree=Mock(), refresh=Mock(),
                              answer_selected=Mock(), checkpoint=Mock(), invalidate=Mock(), config=lambda:{},
                              answer_pages=lambda p:p, record=Mock(), instructions=Mock(), root=Mock())
        app.qtree.selection.return_value=(selected['id'],other['id'])
        app.instructions.get.return_value=''
        app.worker=lambda fn,done,**options:done(fn())
        with patch('app.messagebox.askyesno', return_value=True), patch('app.messagebox.showinfo'):
            with patch('core.answers.fill_missing_answers', return_value={selected['id']:
                       dict(answer='take', rubric='verb', needs_context=False, confirmed=False)}) as fill:
                App.supplement_answers(app)
        self.assertEqual(fill.call_args.args[2], [before['questions'][0]])
        self.assertEqual(selected['write_box'], before['questions'][0]['write_box'])
        self.assertEqual(selected['answer'], 'take')
        for key in ('submissions', 'blank', 'context'):
            self.assertEqual(project[key], before[key])
        self.assertEqual(other, before['questions'][1])


class ConcurrentScanTests(unittest.TestCase):
    def test_close_waits_until_scan_result_is_saved(self):
        app = SimpleNamespace(scan_busy=True, scan_progress=Mock(), status=Mock(),
                              root=Mock(), events=queue.Queue(), poll=Mock(), close=Mock())
        saved=Mock(side_effect=lambda pages:app.root.after_idle.assert_not_called())
        with patch('app.messagebox.askyesno', return_value=True):
            App.close(app)
        self.assertTrue(app.close_after_scan)
        app.events.put(('scan_done',saved,['returned page']))
        App.poll(app)
        saved.assert_called_once_with(['returned page'])
        app.root.after_idle.assert_called_once_with(app.close)
        self.assertFalse(app.close_after_scan)

    def test_close_request_survives_scan_completing_during_confirmation(self):
        app = SimpleNamespace(scan_busy=True, status=Mock(), root=Mock(), close=Mock())
        def confirmation(*args, **kwargs):
            app.scan_busy=False
            return True
        with patch('app.messagebox.askyesno', side_effect=confirmation):
            App.close(app)
        app.root.after_idle.assert_called_once_with(app.close)

    def test_scan_completes_in_its_own_lane_while_answers_are_in_flight(self):
        app = SimpleNamespace(busy=True, answer_task=True, scan_busy=False, scan_progress=Mock(),
                              root=Mock(), events=queue.Queue(), status=Mock(), finish_progress=Mock())
        app.locked=lambda **args:App.locked(app,**args)
        app.poll=lambda:App.poll(app)
        with patch('app.messagebox.showinfo'):
            self.assertTrue(app.locked())
            self.assertFalse(app.locked(batch_scan=True))
            scanned=Mock()
            App.scan_worker(app,lambda:['student page'],scanned)
            event=app.events.get(timeout=3)
            app.events.put(event)
            self.assertTrue(app.locked(batch_scan=True))
            App.poll(app)
            scanned.assert_called_once_with(['student page'])
            self.assertFalse(app.scan_busy)
            self.assertTrue(app.busy and app.answer_task)
            answers=Mock()
            app.events.put(('done',answers,['teacher answer']))
            with patch('app.messagebox.showerror') as error:
                App.poll(app)
                error.assert_not_called()
            answers.assert_called_once_with(['teacher answer'])
            self.assertFalse(app.busy or app.answer_task)
