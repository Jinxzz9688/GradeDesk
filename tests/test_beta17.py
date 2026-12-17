import unittest
from unittest.mock import Mock
import numpy as np
from core.evidence17 import clear_edges,both_exclude,anchored_read
from core.review import commit_review_edit

class Fixes(unittest.TestCase):
    def test_edges(self):
        ref=np.full((200,400,3),255,np.uint8)
        a=ref.copy()
        a[90:110,140:260]=0
        e=dict(ink_state='ink',ink_bbox=[.35,.45,.65,.55])
        self.assertTrue(clear_edges(a,ref,[.3,.3,.7,.7],e))
        a[92:103,257:290]=0
        self.assertFalse(clear_edges(a,ref,[.3,.3,.7,.7],e))
    def test_wrong(self):
        b=[.1,.1,.4,.2]
        def row(s):
            return dict(transcription=s,literal_chars=list(s),answer_bbox=b,mark_box=b,verdict='needs_review',uncertain=True)
        q=dict(id='q',confirmed=True,type='单词拼写',answer='simple',rubric='拼写',prompt='')
        self.assertTrue(both_exclude(row('basic'),row('basir'),q))
        self.assertFalse(both_exclude(row('simple'),row('simpl'),q))
        self.assertFalse(both_exclude(row('basic'),dict(row('basir'),crop_suspect=True),q))
    def test_log(self):
        pane=Mock()
        row=dict(verdict='correct',teacher_verdict=True)
        commit_review_edit(pane,None,row,(dict(verdict='incorrect'),False))
        self.assertEqual(row['correction_log'][0]['before']['verdict'],'incorrect')
    def test_neighbor(self):
        q=dict(id='a',write_box=[.2,.3,.5,.4])
        peer=dict(id='b',write_box=[.2,.45,.5,.55])
        ink={v['id']:dict(ink_bbox=v['write_box'],ink_state='ink') for v in (q,peer)}
        ref=np.full((200,400,3),255,np.uint8)
        scan=ref.copy();scan[65:75,100:140]=0
        self.assertIsNotNone(anchored_read(q,[.1,.28,.6,.42],[q,peer],ink,scan,ref,None))
        self.assertIsNone(anchored_read(q,[.1,.28,.6,.56],[q,peer],ink,scan,ref,None))
