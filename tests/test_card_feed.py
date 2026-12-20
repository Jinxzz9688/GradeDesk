import unittest
from unittest.mock import patch

import cv2
import numpy as np

from core.geometry import decode, encode
from core.scan_alignment import roster_front, register_corner_fiducials
from core.alignment_refinement import refine_alignment


class CardFeedTests(unittest.TestCase):
    def test_raw_name_row_below_default_crop(self):
        im=np.full((1200,900,3),255,np.uint8)
        for x in (90,370,650):
            cv2.line(im,(x,192),(x+150,192),(0,0,0),2)
        im[180:189,433:442]=0
        pg=encode(im)
        with patch('core.scan_alignment.prepare_submission',side_effect=AssertionError):
            got=decode(roster_front(pg,{'pages':[pg],'mapping':[1]},[{'page':1,'omr_boxes':[[.1,.4,.2,.5]]}]))
        self.assertLess(got[:,435].min(),60)
        self.assertLess(len(got),120)

    def test_wide_corner_blocks_do_not_override_wrong_page(self):
        a=np.full((1200,900,3),255,np.uint8)
        for y in (35,1030):
            for x in (10,820):
                a[y:y+14,x:x+66]=0
        b=a.copy()
        for y in range(240,960,40):
            cv2.putText(a,'template',(200,y),0,1,(0,0,0),2)
            cv2.putText(b,'different',(480,y),0,1,(0,0,0),2)
        _,reg=register_corner_fiducials(a,a)
        self.assertEqual(reg['mode'],'corner_fiducials')
        with self.assertRaises(ValueError):
            register_corner_fiducials(a,b)
        with self.assertRaises(ValueError):
            refine_alignment(None,None,dict(matrix=[[1,0,0],[0,1,0]]),[],arrays=(a,b),dense=True)

    def test_dense_feed_correction(self):
        h,w=1400,1000
        a=np.full((h,w,3),255,np.uint8)
        for y in range(100,1330,57):
            for x in range(60,920,115):
                cv2.putText(a,str(x+y),(x,y),0,.55,(0,0,0),1,cv2.LINE_AA)
        yy,xx=np.indices((h,w),dtype=np.float32)
        b=cv2.remap(a,xx,yy+5*np.sin(yy/330),cv2.INTER_LINEAR,borderValue=(255,255,255))
        _,reg=refine_alignment(None,None,dict(matrix=[[1,0,0],[0,1,0]]),
            [dict(id="one",write_box=[.2,.4,.3,.42])],arrays=(a,b),dense=True)
        self.assertEqual(reg['verified_questions'],['one'])
        self.assertLess(reg['heldout_p95_px'],3)
