import copy
import json
import queue
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import cv2
import numpy as np

from app import App
from core.auto_review import grade_with_review
from core.batching import latest_runs, print_plan
from core.dual_review import comparison_text, endpoint_identity, pending_plan, verify
from core.geometry import encode
from core.spending import guarded_call
from core.workflow import Workflow

PAPER=[195,270]
Q=dict(id='q',page=1,label='1',type='词汇匹配',answer='C',prompt='Pick a letter',
       rubric='选择字母',confirmed=True,write_box=[.29,.39,.36,.45],choice_slot_box=[.29,.39,.36,.45])
BOX=[.31,.41,.34,.43]


def item(transcription='A',verdict='incorrect',**kw):
    return dict(id='q',label='1',page=1,mark_box=BOX,ink_bbox=BOX,transcription=transcription,verdict=verdict,**kw)


def conn(model,url,key):
    return dict(provider='自定义 OpenAI兼容接口',model=model,url=url,key=key,timeout_seconds=90)


A=conn('vision-a','https://first.invalid/v1','private-a')
B=conn('vision-b','https://second.invalid/compat','private-b')


class DualReviewTests(unittest.TestCase):
    def test_all_mode_independently_reads_even_a_confident_first_answer(self):
        im=np.full((540,390,3),255,np.uint8)
        scan=im.copy();cv2.putText(scan,'C',(120,232),cv2.FONT_HERSHEY_SIMPLEX,.6,(0,0,0),2)
        template=dict(encode(im),paper_reference='physical_blank_v093',pdf_mm=PAPER)
        page=dict(encode(scan),pdf_mm=PAPER)
        ink={'q':dict(ink_state='ink',ink_bbox=BOX)}
        received=[];log=[];grader={**A,'max_calls':8}
        def api(config,prompt,pages):
            received.append((config['model'],config['url'],config['key'],prompt,pages))
            def transport(c,_,__):
                self.assertIs(c['_meter'],grader['_meter'])
                txt='Z' if c['model']==A['model'] else 'C'
                return json.dumps({'items':[dict(id='q',transcription=txt,is_blank=False,uncertain=False)]}),{
                    'usage':{'total_tokens':100},'seconds':.1}
            return guarded_call(config,prompt,pages,transport)
        with patch('core.scan_alignment.prepare_submission',return_value={1:(page,{})}) as align, \
             patch('core.ink.analyze_ink',return_value=ink),patch('core.engine.call_model',side_effect=api):
            run=grade_with_review(grader,[Q],[template],{'mapping':[1]},PAPER,log.append,reviewer=B,scope='all')
        self.assertEqual(align.call_count,1)
        self.assertEqual([received[i][:3] for i in (0,1)],[(A['model'],A['url'],A['key']),(B['model'],B['url'],B['key'])])
        self.assertTrue(received[1][4])
        self.assertNotIn('"transcription": "Z"',received[1][3])
        self.assertEqual([(x['model_role']) for x in log],['grading','review'])
        self.assertEqual(grader['_meter'],{'calls':2,'tokens':200})
        self.assertEqual(run['auto_review_summary']['conflicts'],1)
        self.assertEqual(run['results'][0]['verdict'],'needs_review')
        self.assertEqual(run['original_results'][0]['transcription'],'Z')
        self.assertEqual(run['dual_review']['items']['q']['second']['transcription'],'C')
        self.assertNotIn('private-',json.dumps(run))

    def test_open_answer_is_rescored_by_audit_model_using_its_own_transcript(self):
        question={**Q,'type':'开放问答','prompt':'Explain your reason.',
                  'answer':'Because it saves water.','rubric':'理由合理即可'}
        pixels=np.full((540,390,3),255,np.uint8)
        page=dict(encode(pixels),pdf_mm=PAPER,paper_reference='physical_blank_v093')
        traces=[]
        def reply(config,prompt,images):
            signing=config['model']
            traces.append((signing,bool(images),prompt))
            if images:
                text='Less water' if signing==A['model'] else 'It saves water'
                result=dict(id='q',transcription=text,is_blank=False,uncertain=False)
            else:
                result=dict(id='q',verdict='correct',reason='合理理由')
            return json.dumps({'items':[result]}),{'usage':{'total_tokens':10}}
        with patch('core.scan_alignment.prepare_submission',return_value={1:(page,{})}), \
             patch('core.ink.analyze_ink',return_value={'q':dict(ink_state='ink',ink_bbox=BOX)}), \
             patch('core.engine.call_model',side_effect=reply):
            run=grade_with_review({**A},[question],[page],{'mapping':[1]},PAPER,lambda _:None,reviewer=B,scope='all')
        self.assertEqual([(m,img) for m,img,_ in traces],[
            (A['model'],True),(A['model'],False),(B['model'],True),(B['model'],False)])
        self.assertIn('"transcription": "It saves water"',traces[-1][2])
        self.assertNotIn('"transcription": "Less water"',traces[-1][2])
        self.assertEqual(run['dual_review']['review_usage']['tokens'],20)

    def test_issues_filter_and_teacher_protection_and_budget_failure(self):
        decided=item()
        initial={'results':[decided],'original_results':[copy.deepcopy(decided)]}
        self.assertEqual(pending_plan(initial,[Q],B,'issues'),{})
        self.assertEqual(pending_plan(initial,[Q],B,'all'),{'q':'location'})
        human={**decided,'manual_mark':True,'reviewed':True,'teacher_verdict':True}
        self.assertEqual(pending_plan({'results':[human]},[Q],B,'all'),{})
        grader={**A,'max_calls':1,'_meter':{'calls':1,'tokens':123}}
        def grader_impl(config,*args,**kwargs):
            def banned(*_):raise AssertionError('Budget must not allow a network call')
            guarded_call(config,'audit',[],banned)
        with patch('core.pipeline.grade_template',side_effect=grader_impl):
            out=verify(grader,B,initial,[Q],[],{},PAPER,lambda _:None,lambda _:None,scope='all')
        self.assertEqual(out['results'],[decided])
        self.assertIn('上限',out['auto_review_summary']['error'])
        self.assertEqual(out['dual_review']['items']['q']['state'],'missing')
        self.assertEqual(pending_plan(out,[Q],B,'all'),{'q':'location'})

    def test_agreement_preserves_the_first_mark_even_when_second_has_no_location(self):
        original=item('C','correct')
        initial={'results':[original]}
        reply=item('(c)','correct',geometry_review=True)
        with patch('core.pipeline.grade_template',return_value={'results':[reply]}):
            out=verify({**A},B,initial,[Q],[],{},PAPER,lambda _:None,lambda _:None,scope='all')
        self.assertEqual(out['results'][0],original)
        self.assertEqual(out['dual_review']['items']['q']['state'],'agreed')
        self.assertEqual(pending_plan(out,[Q],B,'all'),{})

    def test_same_endpoint_with_optional_path_suffix_detects_same_model(self):
        self.assertEqual(endpoint_identity(A),endpoint_identity({**A,'url':A['url']+'/chat/completions/','key':'other'}))

    def test_old_review_and_new_trial_do_not_change_formal_print_and_comparison_is_paired(self):
        first=item('C','correct',reviewed=True,teacher_verdict=True)
        formal={'submission':0,'model':A['model'],'revision':1,'coordinate_space':'template','results':[first]}
        diff=item('Z','incorrect')
        trial={**formal,'results':[diff],'comparison_only':True,'comparison_group':'test','time':'today',
               'dual_review':{'scope':'all','reviewer':{'model':B['model']},'items':{'q':{'state':'conflict','first':diff,'second':first}}}}
        p={'submissions':[dict(id='s',batch_id='x',mapping=[1],pages=[{}],name='test sheet')],
           'runs':[formal,trial],'revision':1}
        self.assertIs(latest_runs(p,'x')[0],formal)
        self.assertEqual(print_plan(p,'x',1,require_calibration=False)[0]['rows'],[first])
        self.assertEqual(App.get_run(SimpleNamespace(review_run_indices=[0],project=p,runbox=SimpleNamespace(current=lambda:0))),formal)
        report='\n'.join(comparison_text(p))
        self.assertIn('初判 0/1；复判 1/1',report)
        self.assertIn('「Z」→ 错误 ｜复判 「C」→ 正确',report)

    def test_multi_sheet_trial_is_saved_separately_from_formal_results(self):
        formal={'submission':0,'revision':8,'results':[item(reviewed=True)]}
        class Harness(Workflow):
            def locked(self):return False
            def grade_connections(self,comparison):return {**A},B,'all'
            def paper_size(self):return PAPER
            def record(self,r):pass
            def show_comparison(self):self.comparison_opened=True
            def worker(self,job,done):done(job())
        w=Harness();w.project={'revision':8,'questions':[Q],'blank':[],
                                'submissions':[dict(name='001'),dict(name='002')],'runs':[formal]}
        w.path='saved.json';w.events=queue.Queue();w.stree=SimpleNamespace(selection=lambda:['0','1'])
        w.progress_text=SimpleNamespace(set=lambda x:None)
        with patch('core.workflow.messagebox.askyesno',return_value=True), \
             patch('core.auto_review.grade_with_review',side_effect=lambda *a,**k:
                   {'results':[item()],'review_pages':{'1':{'image':'student'}},'auto_review_summary':{}}) as grade:
            w.test_model_pair()
        rows=[e[1] for e in w.events.queue if e[0]=='partial_run']
        self.assertTrue(w.comparison_opened)
        self.assertEqual(grade.call_count,2)
        self.assertEqual([x['submission'] for x in rows],[0,1])
        self.assertEqual(w.project['runs'],[formal])
        self.assertEqual(len({x['comparison_group'] for x in rows}),1)
        self.assertTrue(all(r['comparison_only'] and 'review_pages' not in r for r in rows))
