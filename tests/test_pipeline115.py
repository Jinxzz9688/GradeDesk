"""Regression coverage for single-image T/F, anchored fusion, and saved 602 results."""
from collections import Counter
import json
import os
from pathlib import Path
from threading import Barrier
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import cv2
import numpy as np

from core.project_store import load_project
from core.batching import latest_runs
from core.geometry import decode
from core.glyph_rescue_agent import GlyphCrop
from core.layout import review_issue
from core.ownership import separate_choice_ink
from core.pipeline import PIPELINE_VERSION,review_read_floor
from core.review_upgrade import pending_upgrade_rows,replay_choice_row
from core.spending import guarded_call
from core.tf_reader import fuse_tf_readings,grade_tf_group,tf_needs_reread


PAPER=(195,270)


def reply(key,letter,box):
    return {'id':key,'letter':letter,'confidence':'high','ambiguous':False,
            'horizontal_bar_count':1 if letter=='T' else 2,
            'bar_side':'both_sides' if letter=='T' else 'right_only','answer_bbox':box}


class ConcurrentTFTest(unittest.TestCase):
    def setUp(self):
        self.scan=np.full((700,500,3),255,np.uint8)
        self.ref=self.scan.copy()
        self.questions=[dict(id=f'q{i}',label=str(i+1),page=1,type='判断题',answer='T',
                             write_box=[.32,.2+i*.1,.43,.25+i*.1]) for i in range(4)]
        self.ink={}
        for q in self.questions:
            t=round((q['write_box'][1]+.01)*700)
            cv2.line(self.scan,(176,t),(197,t),(0,0,0),2)
            cv2.line(self.scan,(187,t),(187,t+19),(0,0,0),2)
            self.ink[q['id']]=dict(ink_state='ink',ink_bbox=[174/500,(t-2)/700,200/500,(t+21)/700])

    def test_each_request_has_one_image_and_runs_concurrently(self):
        barrier=Barrier(2,timeout=4)
        def read(_,prompt,images):
            self.assertEqual(len(images),1)
            barrier.wait()
            key=next(q['id'] for q in self.questions if json.dumps(q['id']) in prompt)
            return json.dumps({'items':[reply(key,'T',[10,10,35,40])]}),{}
        with patch('core.engine.call_model',side_effect=read) as call:
            rows=grade_tf_group({},self.questions,self.scan,self.ref,self.ink,{},PAPER,lambda _:None)
        self.assertEqual(call.call_count,4)
        for row in rows:
            self.assertFalse(review_issue(row))
            self.assertEqual(row['coordinate_space'],'template')
            self.assertEqual(row['ink_bbox'],self.ink[row['id']]['ink_bbox'])
            self.assertEqual(row['answer_bbox'],row['ink_bbox'])
            self.assertEqual(row['tf_anchor'],'local')

    def test_double_read_accepts_disjoint_model_boxes_but_never_conflicting_letters(self):
        q=self.questions[0];box=[.371,.207,.38,.24]
        evidence=dict(ink_bbox=box,ink_state='ink')
        crop=GlyphCrop({},[.02,.17,.53,.28])
        primary=reply(q['id'],'F',[20,50,45,220])
        second=reply(q['id'],'F',[660,200,740,700])
        self.assertTrue(tf_needs_reread(q,evidence,primary,self.scan,self.ref,crop,None))
        def merge(other):
            return fuse_tf_readings(q,evidence,primary,other,self.scan,self.ref,crop,None,True,PAPER)
        resolved=merge(second)
        self.assertEqual(resolved['verdict'],'incorrect')
        self.assertEqual(resolved['answer_bbox'],box)
        self.assertFalse(review_issue(resolved))
        for other in (reply(q['id'],'T',second['answer_bbox']),{**second,'ambiguous':True},{}):
            self.assertTrue(review_issue(merge(other)))

    def test_shared_request_budget_and_cache(self):
        calls=[]
        config=dict(url='https://grader.invalid/v1',model='flash',max_calls=2)
        def transport(_,prompt,images):
            self.assertEqual(len(images),1)
            calls.append(prompt)
            key=next(q['id'] for q in self.questions if json.dumps(q['id']) in prompt)
            return json.dumps({'items':[reply(key,'T',None)]}),{'usage':{'total_tokens':11}}
        def read(config,prompt,images):
            return guarded_call({**config,'_system':config['_system_prompt']},prompt,images,transport)
        with patch('core.engine.call_model',side_effect=read):
            for _ in range(2):
                rows=grade_tf_group(config,self.questions,self.scan,self.ref,self.ink,{},PAPER,lambda _:None)
                self.assertEqual(sum(row['verdict']=='correct' for row in rows),2)
        self.assertEqual((len(calls),config['_meter']['calls'],config['_meter']['tokens']),(2,2,22))
        self.assertEqual(sum(bool(row.get('model_request_failed')) for row in rows),2)

    def test_resume_targets_unconfirmed_rows_only(self):
        def tf(key,**kw):
            return dict(id=key,verdict='needs_review',tf_status='pending',**kw)
        run=dict(pipeline_version=114,registrations={'1':{}},coordinate_space='template',
                 results=[tf('new'),tf('reviewed',reviewed=True),tf('mark',manual_mark=True),
                          tf('old',tf_reader_version=PIPELINE_VERSION),tf('failed',model_request_failed=True)],
                 review_upgrade_checked=['old','failed'])
        self.assertEqual([r['id'] for r in pending_upgrade_rows(run)],['new','failed'])


class ChoiceSafetyTest(unittest.TestCase):
    def test_outside_box_snap_requires_a_unique_nearby_glyph(self):
        from core.revision_agent import fuse
        q=dict(id='q',page=1,type='选择题',confirmed=True,answer='B',
               write_box=[.25,.40,.30,.44])
        ref=np.full((600,500,3),255,np.uint8)
        scan=ref.copy()
        red=[.192,.407,.229,.44]
        cv2.putText(scan,'B',(97,260),cv2.FONT_HERSHEY_SIMPLEX,.55,(0,0,0),2)
        crop=GlyphCrop({},[0,0,1,1])
        row=dict(id='q',page=1,verdict='needs_review',other_choice_box=red)
        data=dict(inside_status='crossed_out',inside_letter='',outside_status='clean',
                  outside_letter='B',final_choice='B',final_source='outside',confidence='high',
                  final_bbox=[.165,.407,.189,.44])
        with patch('core.revision_agent.separate_choice_ink',return_value=red) as unique:
            resolved=fuse(row,q,[q],{},scan,ref,crop,data,red,PAPER)
            unique.assert_called_once()
        self.assertFalse(review_issue(resolved))
        self.assertEqual(resolved['final_answer_bbox'],red)
        with patch('core.revision_agent.separate_choice_ink',return_value=None):
            self.assertTrue(review_issue(fuse(row,q,[q],{},scan,ref,crop,data,red,PAPER)))
        self.assertTrue(review_issue(fuse(row,q,[q],{},scan,ref,crop,
                                         {**data,'final_bbox':[.255,.407,.28,.44]},red,PAPER)))

    def test_only_a_clean_agreeing_second_read_clears_the_in_place_choice(self):
        from core.auto_review import review_plan
        from core.dual_review import _merge
        box=[.26,.408,.28,.436]
        q=dict(id='q',page=1,type='选择题',confirmed=True,answer='B',
               write_box=[.25,.40,.30,.44])
        first=dict(id='q',transcription='B',verdict='needs_review',revision_state='in_place',
                   choice_in_place_candidate=True,ink_bbox=box)
        second=dict(id='q',transcription='B',verdict='correct',mark_box=box,ink_bbox=box)
        self.assertEqual(review_plan([first],[q]),{'q':'location'})
        self.assertEqual(_merge(first,second,q)[1],'resolved')
        for new in ({**second,'transcription':'D'},{**second,'revision_state':'in_place'},
                    {**second,'transcription':'AB'},{**second,'other_choice_box':box}):
            self.assertTrue(review_issue(_merge(first,new,q)[0]))


@unittest.skipUnless(os.environ.get('GRADEDESK_602_SAMPLE') and os.environ.get('GRADEDESK_602_ARCHIVE'),
                     '需要 602 班离线审查包和同版已对齐真卷')
class Saved602Replay(unittest.TestCase):
    def test_all_pending_rows(self):
        d=load_project(Path(os.environ['GRADEDESK_602_SAMPLE']))
        with ZipFile(os.environ['GRADEDESK_602_ARCHIVE']) as archive:
            index=json.loads(archive.read('待复核索引.json'))
            saved={case['case_id']:json.loads(archive.read(case['case'])) for case in index['cases']}
        batch=next(b for b in d['batches'] if b['name']=='602')
        aliases={i:f'S{n:03d}' for n,i in enumerate(
            (i for i,s in enumerate(d['submissions']) if s.get('batch_id')==batch['id']),1)}
        refs={i+1:decode(t) for i,t in enumerate(d['blank'])}
        qs={q['id']:q for q in d['questions']}
        peers={side:[q for q in qs.values() if q['page']==side] for side in refs}
        results={};resolved=Counter()
        for i,run in sorted(latest_runs(d,batch['id']).items()):
            # The open project may already have been reprocessed. Use the
            # archive for historical states and the project for aligned pixels.
            historical=[case for case in saved.values() if case['paper_alias']==aliases[i]]
            rows=[case['final'] for case in historical]
            old={**run,'results':rows,
                 'dual_review':{'items':{case['question_id']:case['reviews']['dual_review']
                                         for case in historical if 'dual_review' in case['reviews']}},
                 'revision_review':{case['question_id']:case['reviews']['revision_review']
                                    for case in historical if 'revision_review' in case['reviews']}}
            floor=review_read_floor(old)
            base={row['id']:row for row in run['original_results']}
            ink={side:{key:r for key,r in base.items() if r['page']==side} for side in refs}
            scans={side:decode(run['review_pages'][str(side)]) for side in refs}
            for row in rows:
                qid=row['id'];side=row['page'];q=qs[qid]
                key=aliases[i]+'_'+qid.replace(':','_')
                scan,ref=scans[side],refs[side]
                if row.get('tf_status'):
                    historical=saved[key]['final']
                    crop=GlyphCrop({},historical['read_box'])
                    one=historical['tf_reading'];two=historical['tf_second']
                    outside=separate_choice_ink(q,peers[side],scan,ref,ink[side])
                    recheck=tf_needs_reread(q,base[qid],one,scan,ref,crop,outside)
                    new=fuse_tf_readings(q,base[qid],one,two,scan,ref,crop,outside,recheck,PAPER,
                                         peers=peers[side],ink=ink[side])
                    kind='tf'
                else:
                    new=replay_choice_row(old,row,q,peers[side],ink[side],scan,ref,floor.get(qid),PAPER)
                    kind='in_place' if row.get('revision_state')=='in_place' else 'revision'
                results[key]=new
                if not review_issue(new):
                    resolved[kind]+=1
                    self.assertEqual(new['coordinate_space'],'template')
        self.assertEqual(set(results),set(saved))
        self.assertEqual((len(results),dict(resolved)),(204,{'tf':128,'in_place':10,'revision':6}))
        held=('S002_P1_P1-Q1-4','S016_P2_P2-Q4-3','S016_P2_P2-Q3-3','S022_P2_P2-Q3-10',
              'S015_P2_P2-Q3-3','S017_P2_P2-Q3-6','S034_P2_P2-Q3-3','S032_P2_P2-Q3-2')
        held+=tuple(f'S014_P1_P1-Q1-{n}' for n in (1,2,3,4))
        for key in held:
            self.assertTrue(review_issue(results[key]),key)
        released=('S001_P2_P2-Q4-2','S009_P2_P2-Q3-8','S016_P2_P2-Q3-4','S016_P2_P2-Q3-10',
                  'S034_P2_P2-Q3-1','S034_P2_P2-Q3-2','S034_P2_P2-Q3-10')
        released+=tuple(f'S007_P2_P2-Q3-{n}' for n in (4,5,8,9))
        released+=tuple(f'S030_P2_P2-Q3-{n}' for n in (7,8,9))
        for key in released:
            self.assertFalse(review_issue(results[key]),key)
        self.assertFalse(results['S029_P2_P2-Q4-3'].get('other_choice_box'))
        self.assertTrue(review_issue(results['S002_P2_P2-Q4-1']))
