import csv
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fitz
import numpy as np

from core.api_pool import ApiKeyPool, batch_budget, concurrency, parse_keys
from core.dual_review import _merge, reconcile_tie
from core.engine import overlay_pdf
from core.geometry import encode
from core.layout import output_issue, review_issue
from core.learning import PARTIAL_FORMAT, initial_error_tag
from core.marks import STYLES, check_points, init_mark, partial_slash_points
from core.project_stats import project_statistics, write_project_csv
from core.regrade import merge_results, select_work
from core.spelling import spelling_spec, spelling_verdict
from core.spending import SpendingStop, guarded_call


BOX=[.24,.35,.32,.39]


def question(answer='seesaw',key='q'):
    return dict(id=key,label='1',page=1,type='单词拼写',prompt='Fill in the word',
                answer=answer,rubric='按词拼写',confirmed=True,write_box=BOX)


def reading(text,verdict='incorrect',**metadata):
    return dict(id='q',page=1,label='1',transcription=text,uncertain=False,
                literal_chars=list(text),verdict=verdict,answer_bbox=BOX,
                mark_box=BOX,reason='逐字核对',is_blank=False,**metadata)


class SpellingUpgradeTests(unittest.TestCase):
    def test_internal_space_partial_and_real_extra_words_remain_pending(self):
        for reference,raw in (('seesaw','see saw'),('wheelchairs','wheel chairs'),('simple','sim ple')):
            q=question(reference)
            read=reading(raw)
            verdict=spelling_verdict(q,read,spelling_spec(q),True)
            self.assertEqual((verdict['verdict'],verdict['score_ratio']),('partial',.5))
            self.assertFalse(review_issue({**read,**verdict}))
        for reference,raw,proof in (('easier','cha easier',{}),('wheelchairs','one wheelchair',{}),
                                     ('seesaw','see saw',{'revision_state':'in_place'}),
                                     ('seesaw','see saw',{'other_choice_box':BOX})):
            q=question(reference)
            self.assertEqual(spelling_verdict(q,reading(raw,**proof),spelling_spec(q),True)['verdict'],
                             'needs_review')

    def test_equal_wrong_deductions_resolve_with_distinct_words_and_tie(self):
        q=question()
        first,second=reading('seecahl'),reading('seesahl')
        chosen,state=_merge(first,second,q)
        self.assertEqual((chosen['transcription'],state),('seesahl','resolved'))
        for bad in (reading('seesaw'),reading('see saw'),reading('see chairs')):
            self.assertNotEqual(_merge(first,bad,q)[1],'resolved')
        current=reading('seecahl','needs_review')
        self.assertEqual(reconcile_tie(current,first,second,reading('seecal'),q)[1],'resolved')
        self.assertNotEqual(reconcile_tie(current,reading('seesaw','correct'),
                                          second,reading('seecal'),q)[1],'resolved')

    def test_obvious_mismatch_and_strong_confirmation(self):
        second=reading('basir','needs_review')
        second['uncertain']=True
        self.assertEqual(_merge(reading('basic'),second,question('simple'))[1],'resolved')
        tentative=reading('levex','needs_review');tentative['uncertain']=True
        result,state=_merge(reading('levex'),tentative,question('lever'))
        self.assertEqual((result['verdict'],state),('needs_review','uncertain'))
        q=question()
        fixed,status=_merge(reading('seesan'),reading('seesaw','correct'),q,review_model='qwen3.7-plus')
        self.assertEqual((status,fixed['verdict']),('resolved','correct'))
        self.assertNotEqual(_merge(reading('seesan'),reading('seesaw','correct'),q,review_model='flash')[1],'resolved')
        self.assertNotEqual(_merge(reading('seesan'),reading('seesaw','correct'),q,
                                   review_model='qwen-max',initial_model='qwen-plus')[1],'resolved')

    def test_half_mark_vector_crosses_upper_arm_and_pdf_statistics_match(self):
        box=[.2,.25,.3,.32]
        for style in STYLES:
            slash=partial_slash_points(style,box)
            check=check_points(style,box)
            self.assertTrue(all(box[0]<=x<=box[2] and box[1]<=y<=box[3] for x,y in slash))
            start=min(check,key=lambda xy:abs(xy[0]-slash[0][0]))
            end=min(check,key=lambda xy:abs(xy[0]-slash[-1][0]))
            self.assertGreater(start[1],slash[0][1])
            self.assertLess(end[1],slash[-1][1])
        q=question()
        half=reading('see saw','partial',reviewed=True,score_ratio=.5)
        check=reading('seesaw','correct',reviewed=True)
        init_mark(half,reset=True)
        init_mark(check,reset=True)
        self.assertEqual(half['mark_box'],check['mark_box'])
        self.assertIsNone(output_issue(half))
        with fitz.open(stream=overlay_pdf([half],[1],195,270),filetype='pdf') as marked, \
             fitz.open(stream=overlay_pdf([check],[1],195,270),filetype='pdf') as plain:
            self.assertGreater(len(marked[0].get_drawings()),len(plain[0].get_drawings()))
        work=dict(revision=0,questions=[q],submissions=[{}],
                  runs=[dict(revision=0,submission=0,results=[half])])
        result=project_statistics(work)
        self.assertEqual(result['average'],.5)
        self.assertEqual(result['items'][0]['partial'],1)
        self.assertEqual(initial_error_tag(q,half),PARTIAL_FORMAT)
        with TemporaryDirectory() as tmp:
            path=Path(tmp)/'stats.csv'
            write_project_csv(path,result)
            with path.open(encoding='utf-8-sig') as f:
                rows=list(csv.reader(f))
            self.assertEqual(rows[1][-2:],['50.0%','1'])


class RegradeAndPoolTests(unittest.TestCase):
    def test_retry_picks_scan_coords_and_upgrade_resets_fast_baseline(self):
        old=reading('?', 'needs_review')
        fast=dict(revision=0,submission=0,results=[old],grading_mode='fast',
                  coordinate_space='scan',pipeline_version=99,dual_review={'items':{'q':{'state':'conflict'}}})
        project=dict(revision=0,submissions=[dict(batch_id='b',mapping=[1])],runs=[fast])
        q=question()
        self.assertEqual(list(select_work(project,'b',[q],'fast'))[0][2],None)
        fast['coordinate_space']='template'
        self.assertEqual(list(select_work(project,'b',[q],'fast'))[0][2],{'q'})
        self.assertEqual(list(select_work(project,'b',[q],'precise'))[0][2],None)
        latest=reading('seesaw','correct')
        new=dict(results=[latest],original_results=[deepcopy(latest)],auto_review_summary={},grading_mode='precise')
        out=merge_results(fast,new,None,[q],[195,270],preserve_teacher=True)
        self.assertEqual(out['original_results'][0]['verdict'],'correct')
        self.assertNotIn('dual_review',out)
        manual={**fast,'results':[reading('see saw','partial',reviewed=True,teacher_verdict=True)]}
        kept=merge_results(manual,deepcopy(new),None,[q],[195,270],preserve_teacher=True)
        self.assertEqual(kept['results'][0]['verdict'],'partial')
        self.assertEqual(kept['original_results'][0]['verdict'],'correct')

    def test_pool_round_robin_and_cooling_per_key(self):
        self.assertEqual(parse_keys('a, b\n a，c'),('a','b','c'))
        self.assertEqual(concurrency(3),24)
        pool=ApiKeyPool(('a','b','c'))
        self.assertEqual([pool.acquire() for _ in range(3)],['a','b','c'])
        pool.release('a',429)
        self.assertEqual(pool.acquire(),'b')
        self.assertEqual(pool.summary(),(3,1))
        observed=[]
        def transport(config,prompt,pages):
            observed.append(config['key'])
            return ('{}',{'http_status':200,'usage':{'total_tokens':3}}) if config['key']=='keyB' \
                else ('',{'http_status':429,'usage':{}})
        cfg=dict(key='keyA,keyB',url='https://local.invalid',max_calls=10,token_stop=100)
        out,record=guarded_call(cfg,'test',[],transport)
        self.assertEqual((out,observed),('{}',['keyA','keyB']))
        self.assertEqual((record['key_failovers'],cfg['_meter']['calls'],cfg['_meter']['tokens']),(1,2,3))
        self.assertNotIn('keyA',str(record))

    def test_dynamic_budget_reaches_final_papers_and_still_enforces_limit(self):
        capacity=batch_budget(37,19)
        self.assertEqual(capacity,1758)
        cfg=dict(key='local',max_calls=capacity,token_stop=capacity+1)
        def transport(config,prompt,pages):return '{}',{'usage':{'total_tokens':1}}
        for i in range(37*19*2):guarded_call(cfg,str(i),[],transport)
        self.assertEqual(cfg['_meter']['calls'],1406)
        cfg['max_calls']=1406
        with self.assertRaises(SpendingStop):guarded_call(cfg,'one more',[],transport)

    def test_revision_agent_realigns_when_prepared_and_saved_pages_are_missing(self):
        from core.revision_agent import _page_inputs
        page=encode(np.full((50,70,3),255,dtype=np.uint8))
        template={**page,'teacher_layout':'colour','clean_reference':page}
        reg={'alignment_checked':True}
        sub={'mapping':[1],'pages':[page]}
        with patch('core.scan_alignment.prepare_submission',return_value={1:(page,reg)}) as align:
            result=_page_inputs({},[question()],[template],{}, {}, {1}, sub)
        self.assertEqual(result[1][0].shape,result[1][1].shape)
        align.assert_called_once()


    def test_eighteen_parallel_requests_share_pool_and_budget(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier, Lock
        from collections import Counter
        from core.spending import init_request_runtime
        seats=Barrier(18)
        lock=Lock()
        keys=Counter()
        cfg=init_request_runtime(dict(key='a,b,c',url='https://local.invalid',max_calls=20,
                                      token_stop=100,grading_max_workers=24))
        def send(config,prompt,pages):
            with lock: keys[config['key']]+=1
            seats.wait(timeout=8)
            return '{}',{'http_status':200,'usage':{'total_tokens':1}}
        with ThreadPoolExecutor(max_workers=18) as executor:
            received=list(executor.map(lambda i:guarded_call(cfg,str(i),[],send),range(18)))
        self.assertEqual(len(received),18)
        self.assertEqual(keys,{'a':6,'b':6,'c':6})
        self.assertEqual(cfg['_meter']['calls'],18)
        self.assertEqual(cfg['_meter']['tokens'],18)

    def test_second_server_error_cools_only_that_key(self):
        clock=[2]
        pool=ApiKeyPool(('a','b'),clock=lambda:clock[0])
        self.assertFalse(pool.release(pool.acquire({'b'}),503))
        self.assertTrue(pool.release(pool.acquire({'b'}),502))
        self.assertEqual(pool.acquire(),'b')
        clock[0]+=11
        self.assertEqual(pool.acquire(),'a')
