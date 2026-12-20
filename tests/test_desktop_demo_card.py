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

    def test_read_only_demo_and_preserve_layout(self):
        import threading
        from core.demo_answers import read_demo
        page = encode(np.full((400,300,3),255,np.uint8))
        rows = [dict(id='q', label='1', page=1, type='填空题', write_box=[.1,.2,.3,.4]),
                dict(id='k', label='2', page=1, confirmed=True, answer='keep')]
        cfg = dict(url='https://dashscope.aliyuncs.com/compatible-mode/v1', model='example')
        with patch('core.engine.call_model', return_value=('{"answers":{"q":"word","k":"other"}}',{})) as call:
            out = read_demo(cfg, rows, [page], lambda r:None, lambda *a:None, threading.Event())
        self.assertEqual(call.call_count,1)
        self.assertEqual(len(call.call_args.args[2]),1)
        self.assertTrue(call.call_args.args[0]['stream'])
        self.assertEqual([q['answer'] for q in out['questions']],['word','keep'])
        self.assertEqual(out['questions'][0]['write_box'],rows[0]['write_box'])
        self.assertNotIn('answer',rows[0])

    def test_empty_demo_response_preserves_questions(self):
        import threading
        from core.demo_answers import read_demo
        records=[]
        rows=[dict(id='q',label='1',page=1,answer='old')]
        with patch('core.engine.call_model', return_value=('',{'error':'timeout'})):
            with self.assertRaisesRegex(ValueError,'timeout'):
                read_demo(dict(model='test'),rows,[{}],records.append,lambda *a:None,threading.Event())
        self.assertEqual(rows[0]['answer'],'old')
        self.assertEqual(records[0]['stage'],'教师示范卡 第1面')
