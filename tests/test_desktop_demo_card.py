import tempfile
import unittest
from unittest.mock import patch

from server import workflow_ops as wf
from server.session import WorkspaceSession
from core.geometry import encode
import numpy as np


class DemoCardTests(unittest.TestCase):
    def test_demo_file_and_scan_replace_key_not_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            from pathlib import Path
            s = WorkspaceSession(tmp)
            s.project['card_mode'] = True
            page = encode(np.full((400,300,3),255,np.uint8))
            s.project['blank'] = [page]
            path = Path(tmp) / 'demo.png'
            path.touch()
            with patch.object(wf,'load_pages',return_value=[dict(page)]):
                wf.import_setup_files(s,kind='context',paths=[str(path)],teacher_demo=True)
            self.assertTrue(s.project['context'][0]['teacher_demo'])
            self.assertTrue(s.project['context'][0]['answer_key'])
            with patch.object(wf,'capture',return_value=[dict(page)]):
                wf.import_setup_files(s,kind='context',paths=[],scan=True,answer_key=True)
            self.assertEqual(len(s.project['context']),1)
            self.assertTrue(s.project['context'][0]['teacher_demo'])
            with patch.object(wf,'load_pages',return_value=[dict(page),dict(page)]):
                with self.assertRaises(ValueError):
                    wf.import_setup_files(s,kind='context',paths=[str(path)],teacher_demo=True)
            self.assertEqual(len(s.project['context']),1)
            self.assertFalse(s.project['blank'][0].get('teacher_demo'))
