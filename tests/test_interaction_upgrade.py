import copy
import tempfile
import unittest
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from core.geometry import decode, encode
from core.pipeline import grade_template
from core.print_output import print_position_confirmed, remember_print_position
from core.privacy import optional_edge_mask
from core.project_store import load_project, new_project, review_file_signature, write_project
from core.review import ReviewPane
from core.review_fast import FastReviewWindow, IssueQueue, batch_issues, crop_boxes
from core.view_zoom import bind_navigation, bounded_zoom, page_raster_size, resize_centered
from core.workflow import Workflow


class PrivacyAndPrintTests(unittest.TestCase):
    def test_edge_mark_survives_default_and_saved_legacy_mask_settings(self):
        image=np.full((240,200,3),255,dtype=np.uint8)
        image[133:142,189:196]=25
        q=dict(id='q',label='1',page=1,type='简答',prompt='题干',answer='key',rubric='规则',confirmed=True,
               write_box=[.79,.51,.994,.65],bbox=[.79,.51,.994,.65])
        blank=encode(np.full_like(image,255));page=encode(image)
        reg={'matrix':[[1,0,0],[0,1,0]],'scan_size':[200,240]}
        crop_images=[]
        def read(config,prompt,pages,ids,stage,record,grading=False):
            if not grading:crop_images.extend(decode(p) for p in pages)
            return [],set(ids)
        legacy={'privacy_bands':[0,0,0,20]}
        self.assertEqual(optional_edge_mask(legacy),{})
        for opt_in in (False,True):
            with self.subTest(opt_in=opt_in),patch('core.pipeline.read_group',side_effect=read):
                crop_images.clear()
                config={'_privacy_names':None,**optional_edge_mask({**legacy,'privacy_mask_enabled':opt_in})}
                grade_template(config,[q],[blank],{'mapping':[1]},[195,270],lambda _:None,prepared={1:(page,reg)})
                self.assertEqual(len(crop_images),1)
                self.assertTrue(np.any(crop_images[0][:,-14:]<50))

    def test_prepared_batch_starts_without_a_confirmation_or_save_picker(self):
        q=dict(id='q',label='1',page=1,type='简答',prompt='题干',answer='key',rubric='规则',confirmed=True,
               write_box=[.2,.3,.5,.4],bbox=[.2,.3,.5,.4])
        project=new_project()
        project.update(submissions=[dict(batch_id='b',mapping=[1])],layout_engine_version=86)
        from core.layout_approval import approve
        project['questions']=[q]
        approve(project)
        for path in (None,'saved.gradedesk.json'):
            pane=SimpleNamespace(project=project,path=path,checkpoint=Mock(),save=Mock(),
                                 grade_connections=lambda:({'_grading_mode':'fast'},None,'issues'),
                                 paper_size=lambda:[195,270],batch_progress_text=Mock(),batch_progress_bar=Mock(),worker=Mock())
            with patch('core.workflow.messagebox') as dialogs:
                Workflow.start_prepared_batch(pane,'b',None,[q],0)
                pane.worker.assert_called_once()
                self.assertEqual(dialogs.mock_calls,[])
                pane.save.assert_not_called()
                self.assertEqual(pane.checkpoint.call_count,int(path is None))

    def test_legacy_whole_page_hides_header_without_enabling_edge_mask(self):
        image=np.full((200,160,3),255,dtype=np.uint8)
        image[:12]=25;image[130:140,153:160]=25
        q=dict(id='q',label='1',page=1,type='简答',prompt='题干',answer='key',rubric='规则',confirmed=True)
        blank=encode(np.full_like(image,255));page=encode(image)
        reg={'matrix':[[1,0,0],[0,1,0]],'scan_size':[160,200]}
        def read(config,prompt,pages,ids,stage,record,grading=False):
            if not grading:
                model=decode(pages[-1])
                self.assertEqual(model.shape,image.shape)
                self.assertEqual(int(model[:12].min()),255)
                self.assertEqual(int(model[133,157,0]),25)
            return [],set(ids)
        with patch('core.pipeline.read_group',side_effect=read) as model,patch('core.pipeline.seed_layout',side_effect=lambda qs:qs):
            grade_template({'_privacy_names':None},[q],[blank],{'mapping':[1]},[195,270],lambda _:None,prepared={1:(page,reg)})
            self.assertTrue(any(not call.kwargs.get('grading') for call in model.call_args_list))

    def test_print_confirmation_is_local_and_keyed_by_printer_and_paper(self):
        with tempfile.TemporaryDirectory() as directory:
            preferences=Path(directory)/'positions.json'
            with patch('core.print_output.print_position_path',return_value=preferences):
                self.assertFalse(print_position_confirmed('Office',[195,270]))
                remember_print_position('Office',[195,270])
                self.assertTrue(preferences.is_file())
                self.assertTrue(print_position_confirmed(' office ',(195.,270.)))
                self.assertFalse(print_position_confirmed('Office',[210,297]))
                self.assertFalse(print_position_confirmed('Classroom',[195,270]))
                remember_print_position('Classroom',[210,297])
                self.assertTrue(print_position_confirmed('Office',[195,270]))
                self.assertTrue(print_position_confirmed('Classroom',[210,297]))


class ZoomTests(unittest.TestCase):
    def test_constraints_and_fit(self):
        self.assertEqual(bounded_zoom(.31,1/1.15),.30)
        self.assertEqual(bounded_zoom(3.9,1.15),4)
        self.assertAlmostEqual(bounded_zoom(.8,1.15),.92)
        self.assertEqual(page_raster_size((800,1600),(810,530),'page'),(265,530))
        self.assertEqual(page_raster_size((800,1600),(810,530),'width'),(810,1620))
        self.assertEqual(page_raster_size((800,1600),(810,530),1),(800,1600))

    def test_mouse_anchor_and_windows_and_x11_wheel_routes(self):
        canvas=Mock(canvasx=lambda x:x+100,canvasy=lambda y:y+120)
        page=[600,800]
        def draw():
            page[:]=[900,1200]
        resize_centered(canvas,lambda:page,draw,(80,160))
        self.assertAlmostEqual(canvas.xview_moveto.call_args.args[0],(180/600)-(80/900))
        self.assertAlmostEqual(canvas.yview_moveto.call_args.args[0],(280/800)-(160/1200))
        zoom=Mock();bind_navigation(canvas,zoom)
        bindings=dict(call.args for call in canvas.bind.call_args_list)
        canvas.yview.return_value=(0.,1.)
        event=SimpleNamespace(num=None,delta=120,state=0,x=60,y=100)
        self.assertEqual(bindings['<MouseWheel>'](event),'break')
        zoom.assert_called_with(1.15,(60,100))
        canvas.yview.return_value=(.2,.8)
        bindings['<MouseWheel>'](event)
        canvas.yview_scroll.assert_called_once_with(-1,'units')
        event.state=0x4;event.num=5
        bindings['<Button-5>'](event)
        self.assertAlmostEqual(zoom.call_args.args[0],1/1.15)


class ReviewHarness:
    quick_verdict=ReviewPane.quick_verdict
    _apply_verdict=ReviewPane._apply_verdict
    review_card=ReviewPane.review_card
    undo=ReviewPane.undo
    undo_key=ReviewPane.undo_key
    release=ReviewPane.release
    press=ReviewPane.press
    rows=ReviewPane.rows
    motion=ReviewPane.motion
    save_edits=ReviewPane.save_edits
    save_run_edits=ReviewPane.save_run_edits
    confirm_location=ReviewPane.confirm_location

    def __init__(self,path,project):
        class Store(Workflow):
            def paper_size(self):return [195,270]
            def locked(self):return False
        self.app=Store();self.app.project=project;self.app.path=path
        self.app.status=Mock()
        self.app._review_file_baseline=review_file_signature(path,project)
        self.run=project['runs'][0];self.selected=self.run['results'][0]
        self.history=deque(maxlen=40)
        self.drag=None;self.drag_before=None;self.adjusted_position=None
        self.page_index=0;self.w,self.h=500,800
        self.blank=Mock();self.blank.get.return_value=False
        self.trans=Mock();self.trans.get.return_value='student answer'
        self.can=Mock(canvasx=lambda x:x,canvasy=lambda y:y,gettags=lambda _:())
        self.offset=lambda:(0,0)
        self._is_choice=lambda row:False
        self.allowed=lambda:True
        self.sub=lambda:project['submissions'][self.run['submission']]
        self.focus_issue=Mock();self.select=Mock();self.draw=Mock()
        self.advance_if_needed=Mock();self.update_review_tools=Mock()


def review_case(path):
    project=new_project()
    project.update(project_id='test',revision=5)
    base=dict(id='q',label='1',page=1,verdict='needs_review',
              mark_box=[.2,.2,.28,.28],reviewed=False,coordinate_space='template')
    project['submissions']=[dict(batch_id='a',mapping=[1]),dict(batch_id='a',mapping=[1]),
                            dict(batch_id='a',excluded=True,mapping=[1])]
    project['runs']=[dict(submission=i,revision=5,results=[copy.deepcopy(base)],coordinate_space='template')
                     for i in range(3)]
    write_project(path,project)
    return project


class ReviewUpgradeTests(unittest.TestCase):
    def test_undo_verdict_and_drag_restores_the_journal_exactly(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'work.gradedesk.json'
            case=review_case(path);pane=ReviewHarness(path,case)
            row=pane.selected;original=copy.deepcopy(row)
            pane.press(SimpleNamespace(x=110,y=181))
            pane.motion(SimpleNamespace(x=152,y=212))
            pane.release(None)
            dragged=copy.deepcopy(row)
            self.assertNotEqual(dragged['mark_box'],original['mark_box'])
            self.assertEqual(pane.can.move.call_count,1)
            pane.quick_verdict('correct',advance=False)
            self.assertEqual(load_project(path)['runs'][0]['results'][0]['verdict'],'correct')
            self.assertEqual(pane.undo_key(),'break')
            self.assertEqual(row,dragged)
            self.assertEqual(load_project(path)['runs'][0]['results'][0],dragged)
            self.assertEqual(pane.undo_key(),'break')
            self.assertEqual(row,original)
            self.assertEqual(load_project(path)['runs'][0]['results'][0],original)
            self.assertEqual(pane.focus_issue.call_count,2)

    def test_undo_location_click_blank_and_position_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'work.gradedesk.json'
            case=review_case(path);row=case['runs'][0]['results'][0]
            row.update(verdict='incorrect',position_pending=True,geometry_review=True)
            write_project(path,case);pane=ReviewHarness(path,case)
            pending=copy.deepcopy(row)
            pane.press(SimpleNamespace(x=175,y=233))
            located=copy.deepcopy(row)
            self.assertFalse(located['position_pending'])
            self.assertFalse(located['geometry_review'])
            self.assertTrue(located['reviewed'])
            pane.quick_verdict('incorrect',advance=False,blank=True)
            self.assertTrue(row['is_blank'])
            self.assertEqual(row['transcription'],'')
            self.assertTrue(row['reviewed'])
            for expected in (located,pending):
                self.assertEqual(pane.undo_key(),'break')
                self.assertEqual(load_project(path)['runs'][0]['results'][0],expected)
            # Standalone confirm_location still works and is undoable for geometry-only holds.
            row.update(verdict='correct',position_pending=False,geometry_review=True,reviewed=False,
                       mark_box=[.2,.2,.3,.25])
            before_confirm=copy.deepcopy(row)
            pane.confirm_location()
            self.assertTrue(row['reviewed'])
            self.assertFalse(row['geometry_review'])
            self.assertEqual(pane.undo_key(),'break')
            self.assertEqual(load_project(path)['runs'][0]['results'][0],before_confirm)

    def test_fast_queue_skip_grade_cross_sheet_and_undo(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'work.gradedesk.json'
            case=review_case(path);pane=ReviewHarness(path,case)
            queue=IssueQueue(batch_issues(case,pane.run))
            popup=SimpleNamespace(pane=pane,queue=queue,current_crop=object(),render=Mock())
            self.assertEqual(queue.remaining,2)
            self.assertEqual(queue.current[0]['submission'],0)
            # These actions are dispatched by Space, 1, 3 and Ctrl+Z.
            self.assertEqual(FastReviewWindow.dispatch(popup,'skip'),'break')
            self.assertEqual(queue.current[0]['submission'],1)
            self.assertEqual(FastReviewWindow.dispatch(popup,'correct'),'break')
            data=load_project(path)['runs']
            self.assertEqual(data[1]['results'][0]['verdict'],'correct')
            self.assertEqual(data[1]['results'][0]['coordinate_space'],'template')
            self.assertEqual(queue.current[0]['submission'],0)
            FastReviewWindow.dispatch(popup,'blank')
            self.assertIsNone(queue.current)
            self.assertEqual(queue.remaining,0)
            row=load_project(path)['runs'][0]['results'][0]
            self.assertTrue(row['is_blank'])
            FastReviewWindow.dispatch(popup,'undo')
            self.assertEqual(queue.remaining,1)
            self.assertEqual(queue.current[0]['submission'],0)
            self.assertEqual(load_project(path)['runs'][0]['results'][0]['verdict'],'needs_review')
            self.assertEqual(popup.render.call_count,4)

    def test_fast_score_keeps_position_pending_and_does_not_advance_on_save_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'work.gradedesk.json'
            case=review_case(path);pane=ReviewHarness(path,case);row=pane.selected
            row['position_pending']=True
            queue=IssueQueue(batch_issues(case,pane.run))
            pane.save_edits=Mock(return_value=False)
            before=copy.deepcopy(row)
            self.assertFalse(queue.apply('correct',pane.review_card))
            self.assertEqual(row,before)
            self.assertEqual(queue.current[0]['submission'],0)
            pane.save_edits=lambda *rows:ReviewPane.save_edits(pane,*rows)
            self.assertTrue(queue.apply('correct',pane.review_card))
            self.assertEqual(queue.remaining,2)
            self.assertEqual(queue.current[0]['submission'],1)
            self.assertTrue(load_project(path)['runs'][0]['results'][0]['position_pending'])

    def test_review_crop_keeps_original_wide_window_and_off_box_answer(self):
        row=dict(page=1,read_box=[.1,.2,.7,.28],review_read_box=[.34,.22,.55,.28],
                 other_choice_box=[.05,.23,.1,.27],mark_box=[.09,.22,.13,.29])
        question={'write_box':[.3,.23,.4,.27]}
        run=dict(coordinate_space='template')
        crop,target=crop_boxes(run,row,question,True)
        self.assertLess(crop[0],.05)
        self.assertGreater(crop[2],.7)
        self.assertEqual(target,question['write_box'])
        self.assertEqual(crop_boxes(run,row,question,False),(None,None))
