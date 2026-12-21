import copy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock,patch

import fitz

from core.local_preferences import LocalPreferences
from core.marks import cross_lines,mark_options
from core.engine import overlay_pdf
from core.print_output import print_artifact


def mark(verdict='incorrect'):
    return dict(id='q',page=1,verdict=verdict,reviewed=True,mark_box=[.1,.2,.45,.23],manual_mark=True,check_style='圆润勾')


class MarkTests(TestCase):
    def test_persist_and_reset(self):
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'settings.json'
            prefs=LocalPreferences(path)
            prefs.save_equipment(['computer'],[210,297])
            self.assertEqual(prefs.marks(),dict(wrong='circle',hide_correct=False))
            prefs.save_marks(dict(wrong='cross',hide_correct=True))
            reopened=LocalPreferences(path)
            self.assertEqual(reopened.marks(),dict(wrong='cross',hide_correct=True))
            self.assertEqual(reopened.equipment()['items'],['computer'])
            self.assertEqual(mark_options({'wrong':'???','hide_correct':'false'}),mark_options())

    def test_pdf_cross_bottom_right_corner_and_no_distortion(self):
        from core.marks import base_mark_box
        row=mark()
        cb=base_mark_box(row['mark_box'],'incorrect',{'wrong':'cross'},(210,297))
        cx_mm=210*(cb[0]+cb[2])/2+2
        cy_mm=297*(cb[1]+cb[3])/2+1
        with fitz.open(stream=overlay_pdf([row],[1],210,297,2,1,marks={'wrong':'cross'}),filetype='pdf') as doc:
            lines=doc[0].get_drawings()
            self.assertEqual(len(lines),2)
            for line in lines:
                r=line['rect']
                self.assertAlmostEqual(r.width,r.height,places=2)
                self.assertAlmostEqual((r.x0+r.x1)*25.4/144,cx_mm,places=2)
                self.assertAlmostEqual((r.y0+r.y1)*25.4/144,cy_mm,places=2)
        self.assertEqual(row,mark())

    def test_preserve_blank_sheet_and_partial(self):
        rows=[mark('correct'),dict(mark('partial'),page=2)]
        with fitz.open(stream=overlay_pdf(rows,[1,2],210,297,marks={'hide_correct':True}),filetype='pdf') as doc:
            self.assertEqual(len(doc),2)
            self.assertEqual(len(doc[0].get_drawings()),0)
            self.assertGreater(len(doc[1].get_drawings()),5)

    def test_circle_cache_cannot_be_used_for_cross(self):
        with TemporaryDirectory() as tmp,patch('core.print_output.default_print_dir',return_value=Path(tmp)):
            plan=[dict(submission=0,student='001',rows=[mark()])]
            def render():return print_artifact(plan,1,[210,297],[0,0],Path(tmp))
            self.assertFalse(render()[1])
            self.assertTrue(render()[1])
            plan[0]['marks']=dict(wrong='cross')
            self.assertFalse(render()[1])
            self.assertTrue(render()[1])
            plan[0]['marks']['hide_correct']=True
            self.assertFalse(render()[1])


    def test_block_unapproved_hidden_ticks(self):
        self.assertTrue(overlay_pdf([dict(mark('correct'),reviewed=False)],[1],210,297,marks={'hide_correct':True}).startswith(b'%PDF'))
        with self.assertRaises(ValueError):
            overlay_pdf([dict(mark('needs_review'),reviewed=False)],[1],210,297,marks={'hide_correct':True})



