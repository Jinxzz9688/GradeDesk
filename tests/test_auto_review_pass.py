import copy
import json
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from core.auto_review import grade_with_review, merge_auto_review, recheck_completed, review_plan
from core.geometry import encode
from core.spending import SpendingStop


B=[.3,.4,.36,.43]
PAPER=[195,270]


def question(key):
    return dict(id=key,page=1,label=key,confirmed=True,type='词汇匹配',answer='C',
                prompt='Match',rubric='填选项',write_box=B,choice_slot_box=B)


def row(key,verdict='needs_review',text='',**kw):
    return dict(id=key,page=1,verdict=verdict,transcription=text,ink_bbox=B,mark_box=B,**kw)


class SecondPassTests(unittest.TestCase):
    def test_only_actionable_issues_go_to_second_pass(self):
        qs=[question(name) for name in ('bad','clear','teacher','reviewed','dupe','no_context','second','inline')]
        qs[-3]['needs_context']=True
        rows=[row('bad'),row('clear','correct','C'),row('teacher',teacher_verdict=True),
              row('reviewed',reviewed=True),row('dupe',note='两个未划掉'),
              row('no_context'),row('second',auto_review='unresolved'),row('inline',revision_state='in_place')]
        self.assertEqual(review_plan(rows,qs),{'bad':'glyph'})

    def test_second_pass_changes_only_the_proven_result(self):
        inputs=[row('a'),row('b','incorrect','D',geometry_review=True),row('c','correct','C',reviewed=True),
                row('d','needs_review','A'),row('e','incorrect','(d)',geometry_review=True)]
        second=[row('a','correct','C'),row('b','correct','C'),row('c','incorrect','D'),
                row('d','correct','C'),row('e','incorrect','D')]
        out,n=merge_auto_review(inputs,second,[question(k) for k in 'abcde'],
                                {'a':'glyph','b':'location','d':'glyph','e':'location'})
        self.assertEqual(n,2)
        self.assertEqual(out[0]['auto_review'],'resolved')
        self.assertEqual(out[1]['auto_review'],'conflict')
        self.assertIn('初读「D」',out[1]['reason'])
        self.assertEqual(out[2],inputs[2])
        self.assertEqual(out[3]['verdict'],'needs_review')
        self.assertEqual(inputs[0]['verdict'],'needs_review')

    def test_new_sheet_aligns_once_and_rereads_only_the_flagged_glyph(self):
        qa=question('a');qb=question('b');qb.update(write_box=[.4,.6,.46,.63],choice_slot_box=[.4,.6,.46,.63])
        ref=np.full((540,390,3),255,np.uint8)
        cv2.putText(ref,'(  )',(115,225),cv2.FONT_HERSHEY_SIMPLEX,.55,(0,0,0),1)
        scan=ref.copy()
        cv2.ellipse(scan,(126,224),(4,7),0,65,295,(0,0,0),2)
        cv2.putText(scan,'C',(159,336),cv2.FONT_HERSHEY_SIMPLEX,.5,(0,0,0),2)
        template=dict(encode(ref),paper_reference='physical_blank_v093',pdf_mm=PAPER)
        page=dict(encode(scan),pdf_mm=PAPER)
        ink={'a':dict(ink_state='ink',ink_bbox=[.31,.401,.347,.429]),
             'b':dict(ink_state='ink',ink_bbox=[.405,.605,.452,.63])}
        params={'_meter':{'calls':0,'tokens':0}}
        calls=[];log=[]
        def read(config,prompt,images):
            config['_meter']['calls']+=1
            calls.append([p['name'] for p in images])
            if len(calls)==2:
                from core.glyph_rescue_agent import build_crop
                crop=build_crop(scan,qa)
                x,y,u,v=crop.view
                box=[(.31-x)/(u-x),(.401-y)/(v-y),(.347-x)/(u-x),(.429-y)/(v-y)]
                self.assertIn('目标题',prompt)
                return json.dumps(dict(letter='C',state='single',confidence='high',answer_bbox=box)),{}
            rows=[dict(id=k,transcription='C' if k=='b' else '',is_blank=k=='a',uncertain=False) for k in calls[-1]]
            return json.dumps({'items':rows}),{}
        with patch('core.scan_alignment.prepare_submission',return_value={1:(page,{'alignment_checked':True})}) as align, \
             patch('core.ink.analyze_ink',return_value=ink) as locate,patch('core.engine.call_model',side_effect=read):
            run=grade_with_review(params,[qa,qb],[template],{'mapping':[1]},PAPER,log.append)
        self.assertEqual(align.call_count,1)
        self.assertEqual(locate.call_count,1)
        self.assertEqual(calls,[['a','b'],['本题原图宽裁']])
        self.assertEqual(run['auto_review_summary'],dict(attempted=1,resolved=1,remaining=0,
                                                          glyph_expert={'attempted':1,'resolved':1}))
        self.assertEqual(run['original_results'][0]['verdict'],'needs_review')
        self.assertEqual(run['results'][0]['verdict'],'correct')
        self.assertFalse(run['results'][0]['reviewed'])
        self.assertEqual(log[-1]['stage'],'大字与混写专家')

    def test_budget_stop_retains_first_pass_and_it_can_be_resumed(self):
        initial={'results':[row('a')],'original_results':[row('a')]}
        snapshot=copy.deepcopy(initial)
        with patch('core.pipeline.grade_template',side_effect=SpendingStop('停止线')):
            out=recheck_completed({},initial,[question('a')],[],{},PAPER,lambda x:None,lambda x:None)
        self.assertEqual(initial,snapshot)
        self.assertEqual(out['results'],initial['results'])
        self.assertIn('停止线',out['auto_review_summary']['error'])
        self.assertEqual(review_plan(out['results'],[question('a')]),{'a':'glyph'})
