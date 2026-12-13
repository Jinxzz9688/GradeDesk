import json
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, RLock
from unittest.mock import patch

import cv2
import numpy as np

from core.dual_review import _merge, pending_ties, reconcile_tie
from core.grading_modes import connections, crop_with_guard
from core.pipeline import read_group
from core.spelling import spelling_spec
from core.spending import SpendingStop, guarded_call


def reading(text,verdict='correct',**kw):
    return dict(id='x',transcription=text,verdict=verdict,reason='试判',
                mark_box=[.2,.2,.4,.3],ink_bbox=[.2,.2,.4,.3],**kw)


class ModeTests(unittest.TestCase):
    def test_profiles_share_fast_reader_but_only_precise_enables_terra(self):
        args=({'timeout_seconds':30},'test','https://example.com/v1','test')
        fast,luna,_=connections(*args,'fast')
        precise,another,_=connections(*args,'precise')
        self.assertEqual(fast['model'],precise['model'])
        self.assertEqual(luna['model'],another['model'])
        self.assertNotIn('_tie_breaker',fast)
        self.assertEqual(precise['_tie_breaker']['model'],'gpt-6.1-terra')

    def test_crop_includes_leading_ink_without_claiming_neighbor(self):
        ref=np.full((600,1000,3),255,np.uint8)
        cv2.line(ref,(540,193),(800,193),(0,0,0),1)
        scan=ref.copy()
        cv2.rectangle(scan,(515,175),(538,189),(0,0,0),-1)
        cv2.rectangle(scan,(480,175),(501,189),(0,0,0),-1)
        box=[.54,.26,.8,.34]
        q={'id':'q','write_box':box};neighbor={'id':'left','write_box':[.3,.26,.506,.34]}
        guarded,risk=crop_with_guard(scan,ref,q,[q,neighbor],{},box)
        self.assertLessEqual(guarded[0],.515)
        self.assertGreater(guarded[0],.501)
        self.assertFalse(risk)

    def test_a_wider_verified_correct_crop_can_recover_a_clipped_word(self):
        first=reading('painting','needs_review',crop_suspect=True,geometry_review=True,read_box=[.25,.18,.8,.31])
        second=reading('oil painting',spelling_checked=True,read_box=[.2,.18,.8,.31])
        self.assertEqual(_merge(first,second,{})[1],'resolved')
        second['read_box']=first['read_box']
        self.assertEqual(_merge(first,second,{})[1],'uncertain')

    def test_terra_resolves_only_when_independent_evidence_supports_the_result(self):
        first=reading('smarten','incorrect'); second=reading('smarter'); current=reading('smarten','needs_review')
        self.assertEqual(reconcile_tie(current,first,second,reading('smarter'),{})[1],'resolved')
        self.assertEqual(reconcile_tie(current,first,second,reading('other'),{})[1],'uncertain')
        unresolved,state=reconcile_tie(current,second,first,reading('smarten','incorrect'),{})
        self.assertEqual(state,'uncertain')
        self.assertIn('请教师终审',unresolved['reason'])
        self.assertEqual(reconcile_tie(current,first,second,reading('smarten','incorrect'),{})[1],'resolved')
        self.assertFalse(pending_ties({'results':[{**current,'teacher_verdict':True}],
                         'dual_review':{'items':{'x':{'state':'conflict'}}}},[{'id':'x','write_box':[.2,.2,.4,.3]}],{}))

    def test_missing_and_malformed_rows_leave_the_valid_result_available(self):
        data={'items':[{'id':'x','transcription':'oil','uncertain':False},{'id':'z','transcription':False}]}
        with patch('core.pipeline.engine.call_model',return_value=(json.dumps(data),{})):
            good,bad=read_group({'_grading_mode':'fast'},'read',[],['x','y','z'],'stage',lambda _:None)
        self.assertEqual([r['id'] for r in good],['x'])
        self.assertEqual(bad,{'y','z'})

    def test_synonyms_in_a_teacher_rubric_go_to_semantic_grading(self):
        q=dict(confirmed=True,type='短语默写',prompt='打动某人的心',answer="touch one's heart",rubric='同义表达给分')
        self.assertIsNone(spelling_spec(q))

    def test_two_workers_share_the_request_limit_and_keep_successful_cache(self):
        barrier=Barrier(2)
        config={'_request_lock':RLock(),'_meter':{'calls':0,'tokens':0},'_cache':{},'max_calls':2}
        def transport(*_):
            barrier.wait(timeout=3)
            return '{}',{'usage':{'total_tokens':4}}
        def run(prompt):return guarded_call({**config},prompt,[],transport)
        with ThreadPoolExecutor(2) as pool:
            replies=list(pool.map(run,('one','two')))
        self.assertEqual({r['request_number'] for _,r in replies},{1,2})
        self.assertEqual(config['_meter']['tokens'],8)
        with self.assertRaises(SpendingStop):run('three')
        self.assertTrue(run('one')[1]['cached'])
