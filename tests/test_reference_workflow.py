import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import fitz
import numpy as np

from core.engine import pdf_pages
from core.geometry import encode, decode
from core.reference_pair import build_templates, reusable_blank_scans, same_template_images


class ReferenceWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scan=encode(np.full((720,520,3),255,np.uint8),'scan.pdf / 1')
        cls.scan['pdf_mm']=[195.,270.]
        cls.a4=dict(cls.scan,name='A4 original',pdf_mm=[210.,297.])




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
