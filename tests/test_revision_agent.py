import copy
import json
import os
import unittest
from collections import Counter
from pathlib import Path
from threading import Barrier, RLock
from unittest.mock import patch

import cv2
import numpy as np

from core.auto_review import recheck_completed,review_plan
from core.batching import latest_runs
from core.geometry import decode,encode
from core.ink import analyze_ink
from core.layout import review_issue
from core.ownership import separate_choice_ink
from core.project_store import load_project
from core.revision_agent import (SYSTEM_PROMPT,build_crop,fuse,parse_response,pending_revision_ids,
                                 review_revisions,select_answer)
from core.review_cleanup import repair_saved_review


PAPER=[195,270]


def response(inside='',outside='',*,ins='clean',outs='clean',choice='',where='uncertain',confidence='high',bbox=None):
    return dict(inside_status=ins,inside_letter=inside,outside_status=outs,outside_letter=outside,
                final_choice=choice,final_source=where,confidence=confidence,reason='离线测试',final_bbox=bbox)


def encoded_box(crop,box,page_units=False):
    x,y=crop.origin
    w,h=crop.canvas_size
    if page_units:
        pw,ph=crop.page_size
        box=[box[0]*pw,box[1]*ph,box[2]*pw,box[3]*ph]
    l,t,r,b=box
    return [(l-x)*crop.scale/w,((t-y)*crop.scale+crop.header)/h,
            (r-x)*crop.scale/w,((b-y)*crop.scale+crop.header)/h]


def question(key='q',y=.4):
    return dict(id=key,page=1,type='选择题',confirmed=True,answer='B',
                write_box=[.3,y,.47,y+.04],layout_source='manual')


class ExpertTests(unittest.TestCase):
    def test_structured_states_and_all_fusion_branches(self):
        q=question()
        expect=[
            (response(outside='B',ins='crossed_out',choice='B',where='outside'),('B','outside')),
            (response(inside='B',outs='crossed_out',choice='B',where='inside'),('B','inside')),
            (response(inside='B',outs='blank',choice='B',where='inside'),('B','inside')),
            (response(inside='C',outside='C',choice='C',where='inside'),('C','inside')),
            (response(inside='C',outside='C',choice='C',where='outside'),('C','outside')),
            (response(inside='B',outside='C',choice='B',where='inside'),None),
            (response(inside='B',outs='ambiguous',choice='B',where='inside'),None),
            (response(outside='B',ins='crossed_out',choice='B',where='outside',confidence='medium'),None),
            (response(outside='X',ins='crossed_out',choice='X',where='outside'),None),
            (response(outside='A',ins='crossed_out',choice='B',where='outside'),None),
            (response(outside='B',ins='blank',choice='B',where='outside'),None),
        ]
        for data,result in expect:
            with self.subTest(answer=data):
                self.assertEqual(select_answer(q,parse_response(data)),result)
        with self.assertRaises(ValueError):
            parse_response(response(inside='A',ins='crossed_out',outs='blank'))
        with self.assertRaises(ValueError):
            parse_response(response(inside='BD',outs='blank'))

    def test_raw_pixels_and_annotated_coordinates(self):
        q=question()
        scan=np.full((600,800,3),255,np.uint8)
        scan[250:257,300:310]=8
        before=scan.copy()
        outside=[.256,.403,.281,.429]
        crop=build_crop(scan,q,outside)
        decoded=decode(crop.image)
        for box,color in ((q['write_box'],(0,130,0)),(outside,(216,15,26))):
            b=encoded_box(crop,box,True)
            w,h=crop.canvas_size
            l,t,r,_=b
            np.testing.assert_array_equal(decoded[round(t*h),round((l+r)*w/2)],color)
            np.testing.assert_allclose(crop.to_page(b),box,atol=1e-10)
        px=crop.scale*(305-crop.origin[0])
        py=crop.scale*(253-crop.origin[1])+crop.header
        self.assertTrue((decoded[py,px]<15).all())
        np.testing.assert_array_equal(scan,before)
        self.assertIsNone(crop.to_page([.1,.001,.2,.02]))

    def test_routing_has_no_normal_question_cost_and_respects_teacher(self):
        q=question()
        row={'id':'q','verdict':'correct','page':1}
        req={**row,'verdict':'needs_review','revision_state':'ambiguous'}
        self.assertEqual(pending_revision_ids({'results':[row]},[q]),set())
        self.assertEqual(pending_revision_ids({'results':[req]},[q]),{'q'})
        for flag in ('reviewed','teacher_verdict','manual_mark'):
            self.assertFalse(pending_revision_ids({'results':[dict(req,**{flag:True})]},[q]))
        self.assertFalse(review_plan([dict(req,revision_expert='ambiguous')],[q],independent=True,scope='all'))

    def test_parallel_worker_pool_shares_locked_budget(self):
        scan=np.full((800,800,3),255,np.uint8)
        ref=encode(scan)
        ref['paper_reference']='physical_blank_v093'
        questions=[question(str(i),.15+i*.11) for i in range(5)]
        for i,q in enumerate(questions):
            cv2.putText(scan,'B',(272+i*5,round((q['write_box'][1]+.03)*800)),
                        cv2.FONT_HERSHEY_SIMPLEX,.82,(10,10,10),2)
        image=encode(scan)
        rows=[dict(id=q['id'],page=1,revision_state='replaced',verdict='needs_review') for q in questions]
        run={'results':rows}
        lock=RLock()
        budget={'calls':0,'tokens':0}
        config=dict(model='mock',provider='Qwen',url='https://example.invalid',
                    revision_max_workers=2,max_calls=2,token_stop=200,_request_lock=lock,_meter=budget)
        barrier=Barrier(2,timeout=5)
        logs=[]
        model_result=response(ins='ambiguous',outs='blank',confidence='low')

        def transport(c,prompt,images):
            self.assertIs(c['_request_lock'],lock)
            self.assertIs(c['_meter'],budget)
            self.assertEqual(c['_system'],SYSTEM_PROMPT)
            self.assertEqual(len(images),1)
            barrier.wait()
            return json.dumps(model_result), {'usage':{'total_tokens':17}}
        with patch('core.engine._call_model_network',side_effect=transport) as network:
            result,summary=review_revisions(config,config,run,questions,[ref],PAPER,logs.append,
                                           lambda _:None,prepared={1:(image,{'alignment_checked':True})})
        self.assertEqual(network.call_count,2)
        self.assertEqual(budget['calls'],2)
        self.assertEqual(budget['tokens'],34)
        self.assertEqual(len(logs),2)
        self.assertEqual(len(config['_cache']),2)
        self.assertEqual(Counter(r['revision_expert'] for r in result['results']),{'ambiguous':2,'missing':3})
        self.assertTrue(summary['error'])


@unittest.skipUnless(os.environ.get('GRADEDESK_U4_SAMPLE'),'需要 U4 Extend 原项目')
class RealRevisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.project=load_project(Path(os.environ['GRADEDESK_U4_SAMPLE']))
        repair_saved_review(cls.project)
        cls.runs=latest_runs(cls.project,cls.project['submissions'][0]['batch_id'])

    def evidence(self,number,page):
        run=self.runs[number-1]
        peers=[q for q in self.project['questions'] if q['page']==page]
        scan=decode(run['review_pages'][str(page)])
        ref=decode(self.project['blank'][page-1])
        ink=analyze_ink(ref,scan,peers,run['registrations'][str(page)])
        return run,peers,scan,ref,ink

    def test_u4_expected_case_fusion_on_actual_handwriting(self):
        # These letters and boxes are fixture responses, not live model accuracy claims.
        cases=[
            (4,1,2,{1:'B',3:'C',5:'B'},[2]),
            (4,2,3,{1:'B',4:'A',5:'A',6:'B',7:'B',8:'A',9:'B',10:'B'},[]),
            (17,2,4,{1:'T'},[2]),
            (21,2,3,{1:'B',4:'A'},[]),
            (39,2,3,{4:'A'},[]),
        ]
        for number,page,group,answers,ambiguous in cases:
            run,peers,scan,ref,ink=self.evidence(number,page)
            for n in (*answers,*ambiguous):
                key=f'P{page}:P{page}-Q{group}-{n}'
                q=next(q for q in peers if q['id']==key)
                row=next(r for r in run['results'] if r['id']==key)
                with self.subTest(paper=number,id=key):
                    outside=separate_choice_ink(q,peers,scan,ref,ink)
                    self.assertIsNotNone(outside)
                    crop=build_crop(scan,q,outside,row.get('ink_bbox'))
                    if n in ambiguous:
                        data=response(ins='ambiguous',outs='ambiguous',confidence='low')
                        hold=fuse(row,q,peers,ink,scan,ref,crop,parse_response(data),outside,PAPER)
                        self.assertTrue(review_issue(hold))
                        continue
                    letter=answers[n]
                    data=response(outside=letter,ins='crossed_out',choice=letter,where='outside')
                    resolved=fuse(row,q,peers,ink,scan,ref,crop,parse_response(data),outside,PAPER)
                    self.assertFalse(review_issue(resolved))
                    self.assertEqual(resolved['transcription'],letter)
                    self.assertEqual(resolved['verdict'],'correct' if letter==q['answer'] else 'incorrect')
                    self.assertEqual(resolved['final_answer_bbox'],outside)

    def test_revisions_with_no_detected_outside_box_require_tight_location(self):
        for number,key,letter,box,source in (
            (18,'P1:P1-Q1-2','C',[816,312,829,334],'inside'),
            (21,'P1:P1-Q1-4','B',[287,383,312,411],'inside'),
            (26,'P2:P2-Q3-5','A',[84,507,119,550],'outside'),
        ):
            page=int(key[1])
            run,peers,scan,ref,ink=self.evidence(number,page)
            q=next(q for q in peers if q['id']==key)
            row=next(r for r in run['results'] if r['id']==key)
            with self.subTest(paper=number,id=key):
                crop=build_crop(scan,q,None,row.get('all_ink_bbox'))
                data=(response(inside=letter,outs='blank',choice=letter,where='inside') if source=='inside'
                      else response(outside=letter,ins='crossed_out',choice=letter,where='outside'))
                unresolved=fuse(row,q,peers,ink,scan,ref,crop,parse_response(data),None,PAPER)
                self.assertTrue(review_issue(unresolved))
                data['final_bbox']=encoded_box(crop,box)
                resolved=fuse(row,q,peers,ink,scan,ref,crop,parse_response(data),None,PAPER)
                self.assertFalse(review_issue(resolved))
                self.assertEqual(resolved['verdict'],'correct')
                self.assertEqual(resolved['transcription'],letter)

    def test_saved_recheck_does_not_resend_to_general_models(self):
        page=2
        run,peers,scan,ref,ink=self.evidence(4,page)
        keys={'P2:P2-Q3-8','P2:P2-Q3-10'}
        run=copy.deepcopy(run)
        run['results']=[r for r in run['results'] if r['id'] in keys]
        run['original_results']=[r for r in run['original_results'] if r['id'] in keys]
        notes=[]
        model=dict(model='mock',url='https://example.invalid',provider='Qwen',_grading_mode='precise',
                   revision_max_workers=1)
        reviewer={**model,'model':'standard'}
        prepared={2:(run['review_pages']['2'],run['registrations']['2'])}
        responses=[response(outside=letter,ins='crossed_out',choice=letter,where='outside')
                   for letter in ('A','B')]
        with patch('core.engine.call_model',side_effect=[(json.dumps(data),{}) for data in responses]) as call:
            result=recheck_completed(model,run,self.project['questions'],self.project['blank'],{},PAPER,
                                     notes.append,lambda _:None,reviewer=reviewer,prepared=prepared,
                                     evidence_cache={page:ink})
            self.assertFalse(pending_revision_ids(result,self.project['questions']))
        self.assertEqual(call.call_count,2)
        self.assertEqual([r['verdict'] for r in result['results']],['correct','incorrect'])
        self.assertEqual(result['auto_review_summary']['revision_expert'],{'attempted':2,'resolved':2})
        self.assertEqual([r['stage'] for r in notes],['改写专家','改写专家'])

    def test_same_letter_cases_already_cleared_by_p0(self):
        run=self.runs[6]
        ids={'P2:P2-Q3-1','P2:P2-Q3-2'}
        self.assertFalse(ids & pending_revision_ids(run,self.project['questions']))
        for row in run['results']:
            if row['id'] in ids:
                self.assertEqual(row['transcription'],'A')
                self.assertEqual(row['verdict'],'incorrect')
                self.assertFalse(review_issue(row))
