import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch

import cv2
import numpy as np

from core.auto_review import grade_with_review
from core.choices import choice_verdict, normalize_choice_reading
from core.dual_review import locked_choice_conflicts
from core.geometry import decode, encode
from core.glyph_rescue_agent import build_crop, glyph_plan, merge_reading
from core.layout import review_issue
from core.pipeline import grade_template, review_read_floor
from core.project_store import load_project
from core.review_cleanup import repair_saved_review
from core.spending import SpendingStop, guarded_call, init_request_runtime

PAPER=[195,270]


def qrow(key,page=1,group='单选',box=None):
    return dict(id=key,page=page,group=group,label=key,type='选择题',prompt='选择',answer='B',
                rubric='',confirmed=True,write_box=box or [.30,.30,.45,.36],layout_source='manual')


def aligned_page():
    return encode(np.full((450,325,3),255,np.uint8)) | {'pdf_mm':PAPER}


class WideAndQueueTests(unittest.TestCase):
    def test_final_review_rectangle_and_raw_pixels(self):
        q=qrow('q')
        ref=aligned_page() | {'paper_reference':'physical_blank_v093'}
        a=decode(ref)
        cv2.rectangle(a,(252,128),(260,159),(7,7,7),-1)
        old=dict(results=[{'id':'q','other_choice_box':[.745,.28,.81,.36]}],
                 original_results=[{'id':'q','read_box':[.22,.24,.897,.402]}])
        original=old['original_results'][0]['read_box']
        def model(c,prompt,images):
            self.assertEqual(len(images),1)
            self.assertTrue((decode(images[0])[:,:,-1]<10).any())
            return json.dumps({'items':[dict(id='q',transcription='B',is_blank=False,uncertain=False)]}),{}
        with patch('core.engine.call_model',side_effect=model):
            out=grade_template({'_grading_mode':'fast'},[q],[ref],{'mapping':[1]},PAPER,lambda _:None,
                               prepared={1:(encode(a),{'alignment_checked':True})},review_modes={'q':'glyph'},
                               review_floor=review_read_floor(old))
        got=out['results'][0]['review_read_box']
        self.assertLessEqual(got[0],original[0])
        self.assertLessEqual(got[1],original[1])
        self.assertGreaterEqual(got[2],original[2])
        self.assertGreaterEqual(got[3],original[3])
        self.assertGreaterEqual(got[2],.81)

    def test_repeated_choice_and_distinct_or_overwritten_letters(self):
        q=qrow('q')
        for text in ('B B','BB','B、B'):
            row=dict(transcription=text,uncertain=True, note='同类字母')
            self.assertTrue(normalize_choice_reading(q,row))
            self.assertEqual(row['transcription'],'B')
            self.assertEqual(choice_verdict(q,row)['verdict'],'correct')
            self.assertEqual(row['note'],'重复书写同一选项字母')
        for changes in ({'transcription':'BD'},{'transcription':'BB','revision_state':'in_place'},
                        {'transcription':'BB','note':'有原地叠写'}):
            self.assertFalse(normalize_choice_reading(q,dict(changes)))
        self.assertEqual(choice_verdict(q,{'transcription':'BD'})['verdict'],'needs_review')

    def test_duplicate_concurrent_calls_hit_single_cache_and_budget(self):
        cfg=init_request_runtime(dict(model='mock',max_calls=1,grading_max_workers=6))
        arrived=Barrier(6,timeout=5)
        entered=Event()
        release=Event()
        count=[]
        def transport(*args):
            count.append(True);entered.set()
            self.assertTrue(release.wait(5))
            return '{"items":[]}',{'usage':{'total_tokens':9}}
        def one(i):
            arrived.wait()
            return guarded_call(dict(cfg),'同一请求',[],transport)[1]
        with ThreadPoolExecutor(max_workers=6) as pool:
            jobs=[pool.submit(one,i) for i in range(6)]
            self.assertTrue(entered.wait(5))
            release.set()
            logs=[j.result(timeout=5) for j in jobs]
        self.assertEqual(len(count),1)
        self.assertEqual(sum(bool(x.get('cached')) for x in logs),5)
        self.assertEqual(cfg['_meter'],{'calls':1,'tokens':9})
        with self.assertRaises(SpendingStop):
            guarded_call(cfg,'不同请求',[],transport)
        self.assertTrue(cfg['_meter']['stopped'])

    def test_token_limit_prevents_next_paid_request(self):
        cfg=init_request_runtime(dict(model='mock',grading_max_workers=1,token_stop=9))
        entered=Event()
        leave=Event()
        def transport(*args):
            entered.set()
            self.assertTrue(leave.wait(5))
            return '{"items":[]}',{'usage':{'total_tokens':9}}
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(guarded_call,dict(cfg),'first',[],transport)
            self.assertTrue(entered.wait(5))
            second=pool.submit(guarded_call,dict(cfg),'second',[],transport)
            leave.set()
            first.result(timeout=5)
            with self.assertRaises(SpendingStop):
                second.result(timeout=5)
        self.assertEqual(cfg['_meter']['calls'],1)
        self.assertEqual(cfg['_meter']['tokens'],9)

    def test_page_dispatch_does_not_wait_for_another_page(self):
        sent=Event()
        questions=[qrow('a',1),qrow('b',2)]
        pages={i:(aligned_page(),{'alignment_checked':True}) for i in (1,2)}
        def grade(cfg,qs,templates,sub,paper,record,progress,*,prepared,evidence_cache):
            side=next(iter(prepared))
            if side==2:self.assertTrue(sent.wait(6))
            row=dict(id=questions[side-1]['id'],verdict='incorrect',page=side)
            return dict(results=[row],original_results=[row],registrations={},review_pages={})
        def review(cfg,result,*args,**kwargs):
            if result['results'][0]['page']==1:sent.set()
            return dict(result,auto_review_summary=dict(attempted=1,resolved=1,remaining=0))
        with patch('core.scan_alignment.prepare_submission',return_value=pages), \
             patch('core.pipeline.grade_template',side_effect=grade), \
             patch('core.auto_review.recheck_completed',side_effect=review):
            out=grade_with_review({'_parallel_grade_groups':True},questions,[p[0] for p in pages.values()],
                                  {'mapping':[1,2]},PAPER,lambda _:None)
        self.assertEqual([r['id'] for r in out['results']],['a','b'])
        self.assertEqual(out['auto_review_summary']['resolved'],2)

    def test_same_page_sections_are_independent(self):
        q1=qrow('a',group='一 选择')
        q2=qrow('b',group='二 选择',box=[.30,.55,.45,.62])
        page=aligned_page()
        two=Barrier(2,timeout=5)
        def remote(c,prompt,images):
            two.wait()
            return json.dumps({'items':[dict(id=im['name'],transcription='B',
                                             is_blank=False,uncertain=False) for im in images]}),{}
        with patch('core.engine.call_model',side_effect=remote) as call:
            result=grade_template({'_parallel_grade_groups':True,'_grading_mode':'fast'},[q1,q2],
                                  [page],{'mapping':[1]},PAPER,lambda _:None,prepared={1:(page,{})})
        self.assertEqual(call.call_count,2)
        self.assertEqual([r['id'] for r in result['results']],['a','b'])


@unittest.skipUnless(os.environ.get('GRADEDESK_U4_SAMPLE'),'需要 U4 原项目')
class RealGlyphCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project=load_project(Path(os.environ['GRADEDESK_U4_SAMPLE']))
        repair_saved_review(cls.project)
        cls.runs={r['submission']+1:r for r in cls.project['runs']}

    def test_named_raw_crops_and_fusion(self):
        cases=[
            (2,'P2:P2-Q3-8','A',[137,621,173,661],'single','large'),
            (8,'P2:P2-Q3-5','A',[135,506,164,550],'single','large'),
            (20,'P2:P2-Q3-2','B',[126,397,177,443],'single','large'),
            (29,'P1:P1-Q1-1','D',[1011,269,1035,311],'single','wide'),
            (29,'P1:P1-Q1-2','C',[1011,314,1035,342],'single','wide'),
            (37,'P1:P1-Q1-1','D',[704,272,732,305],'mixed','mixed'),
            (37,'P1:P1-Q1-2','C',[699,314,728,344],'mixed','mixed'),
            (25,'P1:P1-Q1-4','B',[250,384,267,408],'repeated','repeat'),
        ]
        questions=self.project['questions']
        for paper,key,letter,box,state,kind in cases:
            with self.subTest(paper=paper,key=key):
                run=self.runs[paper]
                self.assertEqual(glyph_plan(run,questions)[key],kind)
                q=next(q for q in questions if q['id']==key)
                row=next(r for r in run['results'] if r['id']==key)
                page=q['page']
                scan=decode(run['review_pages'][str(page)])
                ref=decode(self.project['blank'][page-1])
                h,w=scan.shape[:2]
                crop=build_crop(scan,q,review_read_floor(run)[key])
                x,y,u,v=crop.view
                l,t,r,b=box
                answer=[round((l/w-x)/(u-x)*1000),round((t/h-y)/(v-y)*1000),
                        round((r/w-x)/(u-x)*1000),round((b/h-y)/(v-y)*1000)]
                peers=[peer for peer in questions if peer['page']==page]
                result=merge_reading(row,q,peers,{},scan,ref,crop,
                    dict(letter=letter,confidence='high',state=state,answer_bbox=answer),PAPER,kind)
                self.assertIsNotNone(result)
                self.assertFalse(review_issue(result))
                self.assertEqual(result['transcription'],letter)
                self.assertEqual(result['verdict'],'correct')

    def test_revision_agent_blocks_red_conflict_and_accepts_independent_left_glyph(self):
        from core.ownership import separate_choice_ink
        from core.revision_agent import build_crop as revision_crop, fuse, parse_response
        examples=((20,'P1:P1-Q2-5','B',[103,1228,155,1289],True),
                  (17,'P2:P2-Q4-2','F',[134,1291,162,1322],False))
        for number,key,letter,px,accepted in examples:
            with self.subTest(number=number):
                run=self.runs[number]
                q=next(q for q in self.project['questions'] if q['id']==key)
                row=next(r for r in run['results'] if r['id']==key)
                scan=decode(run['review_pages'][str(q['page'])])
                ref=decode(self.project['blank'][q['page']-1])
                peers=[p for p in self.project['questions'] if p['page']==q['page']]
                red=separate_choice_ink(q,peers,scan,ref) if not accepted else None
                if not accepted:self.assertIsNotNone(red)
                crop=revision_crop(scan,q,red,row.get('all_ink_bbox'),None if red else review_read_floor(run)[key])
                ox,oy=crop.origin
                w,h=crop.canvas_size
                box=[(px[0]-ox)*crop.scale/w,((px[1]-oy)*crop.scale+crop.header)/h,
                     (px[2]-ox)*crop.scale/w,((px[3]-oy)*crop.scale+crop.header)/h]
                reply=dict(inside_status='crossed_out' if accepted else 'clean',
                           inside_letter='' if accepted else letter,
                           outside_status='clean' if accepted else 'crossed_out',
                           outside_letter=letter if accepted else '',
                           final_choice=letter,final_source='outside' if accepted else 'inside',
                           confidence='high',reason='离线回放',
                           final_bbox=[.138,.202,.265,.794] if accepted else box)
                result=fuse(row,q,peers,{},scan,ref,crop,parse_response(reply),red,PAPER)
                self.assertEqual(not review_issue(result),accepted)

    def test_true_ambiguity_stays_in_queue_and_conflicting_saved_reads_are_locked(self):
        questions=self.project['questions']
        for n,key in ((3,'P1:P1-Q1-1'),(14,'P1:P1-Q1-1'),(19,'P2:P2-Q3-7'),(17,'P2:P2-Q4-2')):
            with self.subTest(paper=n,key=key):
                run=self.runs[n]
                row=next(r for r in run['results'] if r['id']==key)
                self.assertTrue(review_issue(row))
                self.assertNotIn(key,glyph_plan(run,questions))
                if n in (3,19):self.assertIn(key,locked_choice_conflicts(run,questions))
