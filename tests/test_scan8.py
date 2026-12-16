import unittest,tempfile
from pathlib import Path
from unittest.mock import Mock
import numpy as np
from core.early_scan import run_feeder,auto_pages
from core.worksheet_rows import collapse_options
from core.scan_size import check_feed,split_rescan
from core.hanvon_stack import split_stack
from core.answer_sources import clean_background
from PIL import Image


class Scan8(unittest.TestCase):
    def test_scan_notify_before_exit(self):
        from threading import Event
        with tempfile.TemporaryDirectory() as folder:
            ready=Event()
            def run():
                Image.new('RGB',(400,600)).save(Path(folder)/'page-0001.png')
                return ready.wait(4)
            self.assertTrue(run_feeder(run,folder,[195,270],lambda pages:ready.set()))

    def test_feed_repair(self):
        pages=[dict(scan_mm=[195,374 if i<2 else 270]) for i in range(12)]
        _,rows=split_stack([{},{}]+pages,True)
        for r in rows:r['batch_id']='b'
        self.assertEqual(check_feed(rows),['001'])
        project=dict(submissions=rows,batches=[dict(id='b',count=6)],runs=[])
        old=rows[1]
        split_rescan(project,0,[dict(n=i) for i in range(4)])
        self.assertIs(rows[2],old)
        self.assertEqual(rows[1]['pages'][1]['n'],3)
        self.assertEqual(project['batches'][0]['count'],7)

    def test_clean_only_template(self):
        a=np.full((24,24,3),201,np.uint8)
        a[4]=50
        b=clean_background(a)
        self.assertEqual(b[0,0,0],255)
        self.assertEqual(b[4,0,0],50)
        self.assertEqual(a[0,0,0],201)
        self.assertIsNone(auto_pages([{}],'ai',[]))

    def test_options_not_homework(self):
        q=dict(page=1,group='四、对话',label='1.')
        bank=[dict(page=2,group='四、对话',prompt='选项'+x,label=x,answer=x) for x in 'ABC']
        self.assertEqual(collapse_options([q]+bank),[q])
        self.assertEqual(len(q['cross_page_options']),3)
        self.assertEqual(collapse_options(bank),bank)
