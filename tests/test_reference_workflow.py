import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import fitz
import numpy as np

from app import App
from core.engine import pdf_pages
from core.geometry import encode, decode
from core.reference_dialog import ReferenceDialog
from core.reference_pair import build_templates, reusable_blank_scans, same_template_images
from core.workflow import Workflow


class ReferenceWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scan=encode(np.full((720,520,3),255,np.uint8),'scan.pdf / 1')
        cls.scan['pdf_mm']=[195.,270.]
        cls.a4=dict(cls.scan,name='A4 original',pdf_mm=[210.,297.])

    def test_reuse_old_scan_and_keep_current_work(self):
        pages=reusable_blank_scans([self.scan])
        self.assertEqual(pages,[self.scan])
        self.assertEqual(reusable_blank_scans([self.a4]),[])
        new=build_templates([],pages)
        self.assertTrue(same_template_images(pages,new))
        self.assertEqual(new[0]['paper_reference'],'physical_blank_v093')
        app=SimpleNamespace(project={'blank':pages,'questions':[{'page':1,'answer':'kept'}],
                          'submissions':[{'name':'one'}],'runs':[{'revision':1}],
                          'calibrations':{'old':{}},'print_jobs':[1]},
                          paper=Mock(),teacher_answers=Mock(),reviewpane=SimpleNamespace(run=None),
                          invalidate=Mock(),refresh=Mock(),checkpoint=Mock())
        App.commit_reference_pair(app,new,True,True)
        self.assertEqual(app.project['questions'][0]['answer'],'kept')
        self.assertEqual(app.project['submissions'][0]['name'],'one')
        self.assertEqual(app.project['calibrations'],{})
        self.assertEqual(app.project['print_jobs'],[])
        app.paper.set.assert_called_once_with('195,270')
        app.invalidate.assert_called_once()

    def test_scan_front_back_without_picking_files(self):
        app=Workflow()
        app.project={}
        app.local_preferences=SimpleNamespace(devices={'scanner_exe':'console','scanner_profile':'duplex'})
        app.scan_pages=Mock(return_value=[self.scan])
        dialog=SimpleNamespace(pages=[],reused=False,confirmed=Mock(),sync=Mock(),app=app,
                              run_local=lambda task,done,label:done(task()))
        ReferenceDialog.scan_side(dialog,0)
        ReferenceDialog.scan_side(dialog,1)
        self.assertEqual(len(dialog.pages),2)
        self.assertTrue(all(p['template_scan_source']=='device' for p in dialog.pages))
        self.assertEqual([call.args[1] for call in app.scan_pages.call_args_list],[(195,270)]*2)
        self.assertTrue(all(call.args[0]['scanner_profile']=='duplex' for call in app.scan_pages.call_args_list))

    def test_device_bridge_cleans_temporary_file(self):
        outputs=[]
        def fake_device(exe,profile,out,paper):
            outputs.append(out)
            out.write_bytes(b'temporary')
        def fake_load(path):
            self.assertTrue(outputs[0].is_file())
            return [self.scan]
        with patch('core.workflow.scan',side_effect=fake_device),patch('core.workflow.load_pages',side_effect=fake_load):
            pages=Workflow.scan_pages(SimpleNamespace(),{'scanner_exe':'test','scanner_profile':'test'},
                                      (195,270),lambda text:None)
        self.assertEqual(pages,[self.scan])
        self.assertFalse(outputs[0].exists())

    def test_non_a4_electronic_pdf_can_map_to_16k(self):
        # B5 electronic page with distinctive printed features and a known
        # field. Only the scanner output is constrained to physical 16K.
        with fitz.open() as doc:
            page=doc.new_page(width=176*72/25.4,height=250*72/25.4)
            for i in range(18):
                page.insert_text((32+i%3*24,38+35*i),f'{i+1}. Rewrite these words: {i*31} and _______.')
            electronic=pdf_pages(doc.tobytes(),'B5')[0]
        w,h=1106,1531
        matrix=np.float64([[1.02,0,27],[0,1.03,26]])
        image=cv2.warpAffine(decode(electronic),matrix,(w,h),borderValue=(255,255,255))
        scan=encode(image);scan['pdf_mm']=[195,270]
        out=build_templates([electronic],[scan])[0]
        self.assertEqual(out['pdf_mm'],[195,270])
        self.assertEqual(out['image'],scan['image'])
        self.assertGreaterEqual(len(out['native_fields']),18)
        self.assertEqual(build_templates([], [out])[0]['native_fields'],out['native_fields'])
