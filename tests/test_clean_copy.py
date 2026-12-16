import tempfile
import unittest
from pathlib import Path
import fitz
import numpy as np
from core.geometry import encode
from core.clean_copy import export,paper_copy


class PrintCopy(unittest.TestCase):
    def test_ink_color_and_background(self):
        a=np.full((100,100,3),210,dtype=np.uint8)
        a[20:60,10:13]=20
        a[20:60,50:55]=[215,12,44]
        b=paper_copy(a)
        self.assertEqual(b.shape,a.shape)
        self.assertEqual(a[4,4,0],210)
        self.assertEqual(b[4,4,0],255)
        self.assertLess(b[40,11,0],25)
        self.assertEqual(b[40,52].tolist(),[215,12,44])

    def test_duplex_native_pixels_mm_and_feed_guard(self):
        p=encode(np.full((540,390,3),240,dtype=np.uint8))
        with tempfile.TemporaryDirectory() as root:
            pdf=Path(root)/'copy.pdf'
            export([dict(name='1',pages=[p,p])],[195,270],pdf)
            with fitz.open(pdf) as doc:
                self.assertEqual(len(doc),2)
                self.assertAlmostEqual(doc[0].rect.width*25.4/72,195,places=2)
                self.assertEqual(doc[0].get_images()[0][2:4],(390,540))
            before=pdf.read_bytes()
            with self.assertRaises(ValueError):
                export([dict(name='1',pages=[dict(p,suspect_feed=True)])],[195,270],pdf)
            self.assertEqual(pdf.read_bytes(),before)
