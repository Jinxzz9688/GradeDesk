import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

import fitz

from core.local_preferences import LocalPreferences
from core.marks import cross_lines,mark_options
from core.engine import overlay_pdf
from core.print_output import print_artifact
from core.review import ReviewPane
from core.spot_check import trial_remaining,ungraded,audit_rows
from core.workflow import Workflow


def mark(verdict='incorrect'):
    return dict(id='q',page=1,verdict=verdict,reviewed=True,mark_box=[.1,.2,.45,.23],manual_mark=True,check_style='圆润勾')


class MarkTests(TestCase):
    def test_persist_and_reset(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'settings.json'
            prefs=LocalPreferences(path)
            prefs.save_equipment(['computer'],[210,297])
            self.assertEqual(prefs.marks(),dict(wrong='circle',hide_correct=False))
            prefs.save_marks(dict(wrong='cross',hide_correct=True))
            reopened=LocalPreferences(path)
            self.assertEqual(reopened.marks(),dict(wrong='cross',hide_correct=True))
            self.assertEqual(reopened.equipment()['items'],['computer'])
            self.assertEqual(mark_options({'wrong':'???','hide_correct':'false'}),mark_options())

    def test_pdf_cross_bottom_right_corner_and_no_distortion(self):
        from core.marks import base_mark_box
        row=mark()
        cb=base_mark_box(row['mark_box'],'incorrect',{'wrong':'cross'},(210,297))
        cx_mm=210*(cb[0]+cb[2])/2+2
        cy_mm=297*(cb[1]+cb[3])/2+1
        with fitz.open(stream=overlay_pdf([row],[1],210,297,2,1,marks={'wrong':'cross'}),filetype='pdf') as doc:
            lines=doc[0].get_drawings()
            self.assertEqual(len(lines),2)
            for line in lines:
                r=line['rect']
                self.assertAlmostEqual(r.width,r.height,places=2)
                self.assertAlmostEqual((r.x0+r.x1)*25.4/144,cx_mm,places=2)
                self.assertAlmostEqual((r.y0+r.y1)*25.4/144,cy_mm,places=2)
        self.assertEqual(row,mark())

    def test_preserve_blank_sheet_and_partial(self):
        rows=[mark('correct'),dict(mark('partial'),page=2)]
        with fitz.open(stream=overlay_pdf(rows,[1,2],210,297,marks={'hide_correct':True}),filetype='pdf') as doc:
            self.assertEqual(len(doc),2)
            self.assertEqual(len(doc[0].get_drawings()),0)
            self.assertGreater(len(doc[1].get_drawings()),5)

    def test_circle_cache_cannot_be_used_for_cross(self):
        with TemporaryDirectory() as tmp,patch('core.print_output.default_print_dir',return_value=Path(tmp)):
            plan=[dict(submission=0,student='001',rows=[mark()])]
            def render():return print_artifact(plan,1,[210,297],[0,0],Path(tmp))
            self.assertFalse(render()[1])
            self.assertTrue(render()[1])
            plan[0]['marks']=dict(wrong='cross')
            self.assertFalse(render()[1])
            self.assertTrue(render()[1])
            plan[0]['marks']['hide_correct']=True
            self.assertFalse(render()[1])

    def test_canvas_cross_resize_updates_existing_lines(self):
        from core.marks import base_mark_box,mark_options as norm_opts
        row=mark()
        pane=SimpleNamespace(app=SimpleNamespace(mark_options=dict(wrong='cross')),w=800,h=1000,can=Mock(),selected=None)
        ReviewPane.draw_mark(pane,row,0,0)
        self.assertEqual(pane.can.create_line.call_count,2)
        pane.can.create_oval.assert_not_called()
        before=row['mark_box']
        row['mark_box']=[.2,.2,.4,.25]
        ReviewPane.resize_mark(pane,row,before,0,0)
        self.assertEqual(pane.can.create_line.call_count,2)
        nb=base_mark_box(row['mark_box'],'incorrect',norm_opts({'wrong':'cross'}),(195,270))
        px_box=[nb[0]*800,nb[1]*1000,nb[2]*800,nb[3]*1000]
        for i,(a,b) in enumerate(cross_lines(px_box)):
            pane.can.coords.assert_any_call(f'mark_{id(row)}_cross{i}',*a,*b)

    def test_block_unapproved_hidden_ticks(self):
        self.assertTrue(overlay_pdf([dict(mark('correct'),reviewed=False)],[1],210,297,marks={'hide_correct':True}).startswith(b'%PDF'))
        with self.assertRaises(ValueError):
            overlay_pdf([dict(mark('needs_review'),reviewed=False)],[1],210,297,marks={'hide_correct':True})


class ReplayTests(TestCase):
    def test_real_hanvon_trial_and_rewrite(self):
        import os
        from collections import OrderedDict
        from core.project_store import load_project
        from core.review_fast import read_crop
        src=os.environ.get('GRADEDESK_HW_REPLAY')
        if not src:self.skipTest('需要本机 72 题汉王试扫项目')
        p=load_project(Path(src))
        checks=audit_rows(p,p['runs'][0])
        self.assertIn((0,'P1:P1-Q2-1'),[(run['submission'],row['id']) for run,row,_ in checks])
        self.assertEqual(sum(row['id'].startswith('P2:P2-Q4-') for _,row,_ in checks),15)
        cache=OrderedDict()
        questions={q['id']:q for q in p['questions']}
        samples=[item for run in p['runs'] for item in audit_rows(p,run,sheet=True)]
        self.assertEqual(len(samples),72)
        for run,row,_ in samples:
            self.assertIsNotNone(read_crop(p,cache,run,row,questions[row['id']]))

class PilotTests(TestCase):
    def setUp(self):
        self.run=dict(revision=2,submission=1,results=[mark('correct')])
        self.project=dict(revision=2,submissions=[dict(batch_id='other'),dict(batch_id='b'),
                          dict(batch_id='b',excluded=True),dict(batch_id='b')],runs=[self.run],questions=[])

    def test_only_remaining_and_current_version(self):
        self.assertEqual(ungraded(self.project,'b'),[3])
        self.assertEqual(trial_remaining(self.project,self.run),[3])
        self.project['revision']=3
        self.assertEqual(trial_remaining(self.project,self.run),[])

    def test_resume_does_not_schedule_teacher_results(self):
        app=SimpleNamespace(project=self.project,locked=lambda:False,tabs=Mock(),stree=Mock(),run_batch=Mock())
        Workflow.continue_trial(app,self.run)
        app.stree.selection_set.assert_called_once_with('3')
        app.run_batch.assert_called_once_with(missing_only=True)

    def test_confirmed_teacher_stack_can_trial_only_first_ungraded(self):
        from app import App
        app=SimpleNamespace(project=dict(self.project,teacher_stack_batch='b'),tabs=Mock(),stree=Mock(),run_batch=Mock())
        App.grade_confirmed_stack(app,trial=True)
        app.stree.selection_set.assert_called_once_with('3')
        app.run_batch.assert_called_once_with(True)

    def test_read_only_audit_includes_resolved_rewrites_and_tf(self):
        self.run['results']+=[dict(mark('correct'),id='r',revision_state='replaced',final_answer_bbox=[.1,.1,.2,.2]),
                              dict(mark('incorrect'),id='s',tf_reading={'letter':'F'})]
        old=copy.deepcopy(self.project)
        self.assertEqual([row['id'] for _,row,_ in audit_rows(self.project,self.run)],['r','s'])
        self.assertEqual(len(audit_rows(self.project,self.run,sheet=True)),3)
        self.assertEqual(self.project,old)
