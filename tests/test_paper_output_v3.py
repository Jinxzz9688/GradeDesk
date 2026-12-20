import unittest
from unittest.mock import patch
import fitz
from core.print_reframe import batch_frame,projection_for,project_point
from core.print_calibration import saved_calibration
from core.stat_sheet import Canvas,fill_card_answer


class PaperOutput(unittest.TestCase):
    def test_card(self):
        with fitz.open() as doc:
            page=doc.new_page(width=200,height=200)
            canvas=Canvas(page,None,frame=page.rect)
            q=dict(omr_boxes=[[.1,.2,.2,.3],[.2,.2,.3,.3]])
            self.assertTrue(fill_card_answer(canvas,q,'B',(1,0,0)))
            self.assertFalse(fill_card_answer(canvas,q,'C',(1,0,0)))
            self.assertFalse(fill_card_answer(canvas,{},'B',(1,0,0)))
            drawings=page.get_drawings()
            self.assertEqual(len(drawings),1)
            self.assertIn(fitz.Point(50,50),drawings[0]['rect'])

    def test_six(self):
        shifts=[1,0,1,2,.002,0]
        settings=dict(print_geometry={'1':dict(printer='',paper=[210,297],shifts=shifts)})
        self.assertEqual(saved_calibration(settings,1,[210,297]),shifts)

    @patch('core.print_reframe.page_key',return_value='abc')
    def test_scale(self,_):
        reg=dict(accepted=True,alignment_checked=True,template_size=[100,100],
                 scan_size=[100,100],matrix=[[.88,0,6],[0,.88,2]])
        run=dict(revision=1,submission=0,coordinate_space='template',registrations={'1':reg})
        p=dict(revision=1,submissions=[dict(batch_id='b')],blank=[{}],runs=[run])
        m=projection_for(batch_frame(p,'b',1,[210,297]))
        self.assertAlmostEqual(project_point(.5,.9,m)[1],.812)
        reg['accepted']=False
        with self.assertRaises(ValueError):
            batch_frame(p,'b',1,[210,297])
