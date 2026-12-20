import unittest
import cv2
import numpy as np
from core.card_layout import locate, header_region, merge_answers
from core.roster_matcher import match_roster
from core.engine import upload_image
from core.geometry import encode

class CardTests(unittest.TestCase):
    def test_grid(self):
        image=np.full((1500,1100,3),255,np.uint8)
        for x in (100,400,700):
            cv2.line(image,(x,240),(x+200,240),(0,0,0),2)
        self.assertGreater(header_region(image)[3],.16)
        for x in (130,440):
            for j in range(4):
                cv2.rectangle(image,(x+26*j,450),(x+26*j+24,470),(0,0,0),2)
        qs=[dict(type='涂卡单选',write_box=[.2,.3,.4,.32]) for _ in range(2)]
        self.assertEqual(locate(image,qs),2)
        self.assertLess(qs[0]['write_box'][2],qs[1]['write_box'][0])

    def test_names(self):
        people=[dict(id=str(i),name=n,number=str(i)) for i,n in enumerate(('示例甲','示例乙'),1)]
        readings={i:dict(raw_name=s['name'],raw_student_no='1',name_confidence='high') for i,s in enumerate(people)}
        self.assertEqual([r['student_id'] for r in match_roster(readings,people).values()],['1','2'])

    def test_reuse(self):
        q=dict(page=1,label='5',write_box=[.1,.1,.2,.2])
        updated=merge_answers([q],[dict(page=1,label='5',answer='B')])[0]
        self.assertEqual(updated['answer'],'B')
        self.assertEqual(updated['write_box'],[.1,.1,.2,.2])
        with self.assertRaises(ValueError):merge_answers([q],[dict(page=1,label='7')])

    def test_large(self):
        p=encode(np.random.default_rng(10).integers(0,256,(1300,1300,3),dtype=np.uint8))
        self.assertTrue(upload_image(p).startswith('data:image/jpeg'))
        self.assertTrue(p['image'].startswith('iVBOR'))
