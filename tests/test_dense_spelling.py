"""Replay a real adjacent-row transcription failure without network calls."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from core.auto_review import merge_auto_review, review_plan
from core.ownership import dense_spelling_rows
from core.pipeline import grade_template
from core.scan_alignment import prepare_submission


class DenseSpellingTests(unittest.TestCase):
    def test_nearby_staggered_rows_in_same_section(self):
        def row(key, box):
            return {'id':key, 'page':1, 'write_box':box, 'layout_source':'manual'}
        first=row('Q2-5',[.20,.59,.35,.62])
        second=row('Q2-6',[.41,.62,.56,.65])
        unrelated=row('Q3-1',[.40,.60,.54,.63])
        peers=[first,second,unrelated]
        self.assertEqual(dense_spelling_rows(peers,{q['id'] for q in peers}),{'Q2-5','Q2-6'})

    @unittest.skipUnless(os.environ.get('GRADEDESK_DENSE_SAMPLE'),'需要本地真实样卷项目')
    def test_real_paper_59_guards_wrong_row_then_accepts_proven_reads(self):
        path=Path(os.environ['GRADEDESK_DENSE_SAMPLE'])
        project=json.loads(path.read_bytes())
        archived=project['runs'][58]
        sub=project['submissions'][archived['submission']]
        self.assertTrue(sub['name'].endswith(' / 017'))
        words=('stubborn','smarter','bridge','below','pushed','coldest','hungry')
        expected={f'P1:P1-Q2-{i}':word for i,word in enumerate(words,1)}
        affected={f'P1:P1-Q2-{i}' for i in range(3,7)}
        old={r['id']:r['transcription'] for r in archived['results']}
        self.assertEqual([old[k] for k in sorted(affected)],['smarter','bridge','below','pushed'])
        questions=project['questions']
        templates=project['blank']
        prepared=prepare_submission(templates,sub,questions)
        cache={}
        requests=[]

        def run(transcriptions, modes=None):
            def reader(config,prompt,images,ids,stage,record,grading=False):
                self.assertFalse(grading)
                self.assertEqual(len(ids),len(images))
                self.assertTrue(all('本题手写图' in image['tag'] for image in images))
                requests.append(stage)
                start=prompt.index('只返回这些ID，每题恰好一次：')+len('只返回这些ID，每题恰好一次：')
                desc=json.JSONDecoder().raw_decode(prompt[start:])[0]
                reads=[]
                for item in desc:
                    key=item['id']
                    text=transcriptions[key]
                    # A shifted read either omits the box or points to a
                    # blank margin of the current question's isolated crop.
                    wrong=key in affected and text!=expected[key]
                    bbox=([.01,.01,.04,.05] if key.endswith(('-4','-6')) else None) if wrong else item['ink_hint_in_crop']
                    reads.append(dict(id=key,transcription=text,literal_chars=list(text),answer_bbox=bbox,
                                      uncertain=False,is_blank=False))
                return reads,set()
            with patch('core.pipeline.read_group',side_effect=reader):
                result=grade_template({'_grading_mode':'fast'},questions,templates,sub,
                                      project['settings']['paper'],lambda _:None,only_ids=set(expected),
                                      review_modes=modes,prepared=prepared,evidence_cache=cache)
            json.dumps(result)
            return {r['id']:r for r in result['results']}

        corrupted=run(old)
        self.assertTrue(all(corrupted[key]['verdict']=='needs_review' for key in affected))
        plan=review_plan(list(corrupted.values()),questions)
        self.assertEqual(plan,{key:'line' for key in affected})
        verified=run(expected,plan)
        merged,resolved=merge_auto_review(list(corrupted.values()),list(verified.values()),questions,plan)
        self.assertEqual(resolved,4)
        correct={row['id']:row for row in merged}
        for key,word in expected.items():
            with self.subTest(key=key):
                row=correct[key]
                self.assertEqual((row['transcription'],row['verdict']),(word,'correct'))
                self.assertFalse(row['geometry_review'])
                ink=row['ink_bbox']
                mark=row['mark_box']
                self.assertTrue(ink[1] <= (mark[1]+mark[3])/2 <= ink[3])
        self.assertEqual(requests,['拼写转录','自动复读'])
