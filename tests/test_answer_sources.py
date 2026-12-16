import unittest
from unittest.mock import patch
import numpy as np
from core.answer_sources import student_stack,masked,instructions
from core.hanvon_stack import split_stack
from core.geometry import encode,decode
from core.stat_sheet import base_image

class AnswerSourceTests(unittest.TestCase):
    def test_single_student(self):
        p=dict(n=1)
        template,rows=split_stack(student_stack([p],False,'ai',print),False)
        self.assertIs(rows[0]['pages'][0],p)
        self.assertIsNot(template[0],p)
        with self.assertRaises(ValueError):base_image(template[0])

    def test_duplex(self):
        pages=[dict(n=i) for i in range(6)]
        template,rows=split_stack(student_stack(pages,True,'electronic',print),True)
        self.assertEqual([p for r in rows for p in r['pages']],pages)
        self.assertEqual(template[0]['answer_mode'],'electronic')
        self.assertIn('禁止自行',instructions('electronic'))
        self.assertIn('独立解题',instructions('ai'))
        with self.assertRaises(ValueError):student_stack(pages[:3],True,'ai',print)

    def test_consensus(self):
        img=np.zeros((20,20,3),np.uint8)
        with patch('core.teacher_layout.aligned_samples',return_value={1:[img]*5}):
            pages=student_stack([dict(n=i) for i in range(5)],False,'ai',print)
        self.assertTrue(pages[0]['student_consensus'])
        self.assertEqual(len(pages),6)

    def test_mask_copy(self):
        page=dict(encode(np.zeros((100,30,3),np.uint8)),tag='p')
        copy=decode(masked(page,14))
        self.assertTrue((copy[:14]==255).all())
        self.assertFalse(copy[14:].any())
        self.assertFalse(decode(page).any())
