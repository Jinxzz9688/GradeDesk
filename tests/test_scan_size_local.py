import base64
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch

from PIL import Image
from core.equipment import paper_mm,paper_label,preferences
from core.local_preferences import LocalPreferences
from core.hanvon_stack import scan_stack,split_stack
from core.hanvon_webscan import _page
from core.scan_size import measurement,scan_problem,replace_scan,change_stack_paper
from core.scan_alignment import prepare_submission


PAPER=[195,270]


class FeederTests(unittest.TestCase):
    def test_real_hw3125_dimensions_and_minor_feed_variation(self):
        for size in [(2302,3212),(2304,3204),(2302,3200),(2300,3194),(2302,3250)]:
            page=measurement(size,PAPER,(299.9994,299.9994))
            self.assertFalse(scan_problem([page],teacher=True))
            self.assertEqual(page['pdf_mm'],PAPER)
        self.assertEqual(page['scan_policy'],'fit')
        self.assertGreater(page['scan_mm'][1],273)

    def test_resolution_and_mismatched_paper(self):
        self.assertEqual(measurement((1535,2126),PAPER,(200,200))['scan_dpi'],200)
        self.assertEqual(measurement((2302,3200),PAPER,(96,96))['scan_dpi'],300)
        page=measurement((2480,3508),PAPER)
        self.assertTrue(scan_problem([page],teacher=True))
        self.assertFalse(scan_problem([page]))
        self.assertNotEqual(page['pdf_mm'],PAPER)
        project=dict(blank=[page],submissions=[dict(pages=[page.copy()])])
        change_stack_paper(project,[210,297])
        self.assertFalse(scan_problem(project['blank'],teacher=True))
        self.assertEqual(project['submissions'][0]['pages'][0]['pdf_mm'],[210,297])


    def test_rescan_only_changes_one_sheet(self):
        _,subs=split_stack([dict(n=i) for i in range(6)],True)
        first,second=subs
        first.update(batch_id='b',student_id='s1',last_error='error')
        second.update(batch_id='b')
        run=dict(submission=1,revision=1,results=[dict(verdict='correct',reviewed=True)])
        project=dict(submissions=subs,runs=[run],revision=1)
        original=first['pages']
        with self.assertRaises(ValueError):replace_scan(project,0,[{}])
        with self.assertRaises(ValueError):replace_scan(project,0,[{},measurement((700,800),PAPER)])
        self.assertIs(first['pages'],original)
        pages=[dict(n=7),dict(n=8)]
        replace_scan(project,0,pages)
        self.assertEqual(first['pages'],pages)
        self.assertEqual(first['student_id'],'s1')
        self.assertNotIn('last_error',first)
        self.assertIs(project['runs'][0],run)
        with self.assertRaises(ValueError):replace_scan(project,1,pages)
        self.assertEqual(second['pages'],[dict(n=4),dict(n=5)])


    def test_custom_size_remembered(self):
        size=paper_mm('185.5 × 260.25')
        self.assertEqual(paper_mm(paper_label(size)),[185.5,260.25])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'settings.json'
            LocalPreferences(path).save_equipment(['computer','scanner'],size)
            self.assertEqual(preferences(LocalPreferences(path))['paper'],size)
        for bad in ('0×20','100×nan','195×','-100×180','190.555×260','180×601'):
            with self.assertRaises(ValueError):paper_mm(bad)
