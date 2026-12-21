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
from core.review_fast import FastReviewWindow, IssueQueue, batch_issues, crop_boxes
from core.view_zoom import bind_navigation, bounded_zoom, page_raster_size, resize_centered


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
