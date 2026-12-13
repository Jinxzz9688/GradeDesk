"""Optional real-data QA. Fixture stays outside the distribution."""
import copy
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from core.project_store import load_project
from core.geometry import decode
from core.ink import analyze_ink
from core.layout import ink_location_needs_review,place_mark
from core.marks import valid_box
from core.pdf_reference import register_clean
from core.reposition import rebuild_printed_layout,relocate_pending


@unittest.skipUnless(os.environ.get('GRADEDESK_PROJECT10'), '需指定本地项目10（不随包分发）')
class Project10Tests(unittest.TestCase):
    @patch('core.engine.call_model',side_effect=AssertionError('测试不得调用模型'))
    def test_blank_layout_six_original_scans_and_mark_placements(self,_):
        p=load_project(Path(os.environ['GRADEDESK_PROJECT10']))
        pages=p['blank'];paper=[195,270]; questions=rebuild_printed_layout(p['questions'],pages)
        ids={f'P1:P1-Q{section}-{n}' for section,count in ((2,7),(3,3)) for n in range(1,count+1)}
        targets={q['id']:q for q in questions if q['id'] in ids}
        self.assertEqual(set(targets),ids)
        judgments=[q for q in targets.values() if '-Q3-' in q['id']]
        self.assertEqual({q['layout_source'] for q in judgments},{'ocr_parentheses_v096'})
        j1,j2,j3=sorted(judgments,key=lambda q:q['write_box'][1]);
        self.assertLessEqual(j1['write_box'][3],j2['write_box'][1]);self.assertLessEqual(j2['write_box'][3],j3['write_box'][1])
        self.assertEqual(len(p['submissions']),6)
        for run in p['runs']:
            sub=p['submissions'][run['submission']]
            bypage={}
            for side,scan in zip(sub['mapping'],sub['pages']):
                blank=pages[side-1];aligned,reg=register_clean(blank,scan)
                bypage[side]=analyze_ink(decode(blank),decode(aligned),[q for q in questions if q['page']==side],reg)
            originals={r['id']:r for r in run['results']}
            for k,q in targets.items():
                with self.subTest(submission=run['submission']+1, question=k):
                    r={**originals[k],**bypage[q['page']][k]}
                    self.assertTrue(valid_box(r['ink_bbox']))
                    box=r['ink_bbox']; core=q['write_box']
                    self.assertLess(abs((box[1]+box[3]-core[1]-core[3])/2), .032)
                    self.assertGreater(min(box[2],core[2])-max(box[0],core[0]),0)
                    if r['verdict'] in ('correct','incorrect'):
                        r['geometry_review']=ink_location_needs_review(r,q)
                        place_mark(r,q,paper)
                        self.assertFalse(r['position_pending']);self.assertTrue(valid_box(r['mark_box']))
                        if r['verdict']=='correct':
                            for axis in (0,1):self.assertAlmostEqual(sum(box[axis::2]),sum(r['mark_box'][axis::2]))
            updated=copy.deepcopy(run)
            relocate_pending(updated,questions,pages,paper,rebuild=True,prepared=True)
            for before,after in zip(run['results'],updated['results']):
                if before['reviewed']:self.assertEqual(before,after)
                if before['id'] in ids:self.assertEqual(before['verdict'],after['verdict'])
