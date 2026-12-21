import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import fitz

from core.print_calibration import command_point, output_calibration
from core.print_output import write_face_pdf, write_print_probe
from core.review import review_raster_size
from core.workflow import Workflow


class OutputGeometryTests(unittest.TestCase):
    def test_inverse_recovers_template_points_under_translation_and_stretch(self):
        paper=(195,270)
        shifts=output_calibration(-1,-8,2,0,paper)
        for x,y in [(90,35),(97.5,135),(100,235)]:
            a,b=command_point(x,y,paper,shifts)
            t=(b-35)/200
            self.assertAlmostEqual(a-1+3*t,x)
            self.assertAlmostEqual(b-8+8*t,y)
        # Top and bottom shifts cannot be replaced by one global offset.
        self.assertAlmostEqual(command_point(90,235,paper,shifts)[1],235)
        self.assertGreater(command_point(90,35,paper,shifts)[1],42)

    def test_pdf_page_identity_order_and_calibrated_mark(self):
        paper=(195,270);mm=72/25.4
        rows=lambda y:[dict(id='q',page=1,reviewed=True,verdict='incorrect',
                            mark_box=[.46,y-.01,.51,y+.01])]
        plan=[dict(submission=i,student=str(i+1),rows=rows(y)) for i,y in enumerate((.25,.6))]
        with tempfile.TemporaryDirectory() as tmp:
            path,order,_=write_face_pdf(plan,1,paper,[0,0],Path(tmp),[0,-8,0,0])
            with fitz.open(path) as doc:
                self.assertEqual([p.get_label() for p in doc],['Sheet-001','Sheet-002'])
                self.assertEqual([item['纸张编号'] for item in order],['1','2'])
                for p,y in zip(doc,(.25,.6)):
                    self.assertFalse(p.get_images())
                    box=p.get_drawings()[0]['rect']
                    self.assertAlmostEqual((box.y0+box.y1)/(2*mm),command_point(0,270*y,paper,[0,-8,0,0])[1],places=3)
            probe=write_print_probe(paper,Path(tmp))
            with fitz.open(probe) as doc:
                self.assertIn('print test: A',doc[0].get_text())
                self.assertIn('print test: B',doc[1].get_text())
                self.assertIn('y=235 mm',doc[1].get_text())

    def test_front_off_by_default_and_front_back_independent(self):
        w=Workflow()
        self.assertFalse(w._reverse_face(1))
        w.front_reverse=SimpleNamespace(get=lambda:True)
        w.back_reverse=SimpleNamespace(get=lambda:False)
        self.assertTrue(w._reverse_face(1));self.assertFalse(w._reverse_face(2))

    def test_switch_back_to_existing_calibration_window(self):
        w=Workflow();w.locked=lambda:False;w.paper_size=lambda:[195,270];w.project={}
        w.print_cal_context=(id(w.project),[195,270]);w.print_cal_window=Mock()
        with patch('core.workflow.tk.Toplevel') as create:
            w.print_calibration_dialog()
        create.assert_not_called()
        for name in ('deiconify','lift','focus_force'):
            getattr(w.print_cal_window,name).assert_called_once_with()
        win=w.print_cal_window
        w.close_print_calibration()
        win.destroy.assert_called_once_with()
        self.assertIsNone(w.print_cal_window)

    def test_zoom_preserves_paper_aspect(self):
        self.assertEqual(review_raster_size((780,1080),(800,540),'page'),(390,540))
        self.assertEqual(review_raster_size((780,1080),(780,540),'width'),(780,1080))
        self.assertEqual(review_raster_size((780,1080),(780,540),1.5),(1170,1620))

    def test_next_submission_follows_batch_not_run_list_order(self):
        from unittest.mock import Mock
        from core.review import ReviewPane
        runs=[dict(submission=i,revision=4) for i in (2,0,1)]
        subs=[dict(batch_id='x'),dict(batch_id='x',excluded=True),dict(batch_id='x')]
        project=dict(runs=runs,submissions=subs,revision=4)
        app=SimpleNamespace(project=project,runbox=Mock(),status=Mock())
        view=SimpleNamespace(app=app,run=runs[1],sub=lambda:subs[0],allowed=lambda:True,
                             load=Mock(),can=Mock())
        ReviewPane.adjacent_run(view,1)
        app.runbox.current.assert_called_once_with(0)
        view.load.assert_called_once_with(runs[0])
