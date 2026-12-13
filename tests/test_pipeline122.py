
import os
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from core.dual_review import _merge, _spelling_pair, reconcile_tie
from core.geometry import encode
from core.grading_modes import crop_with_guard
from core.layout import review_issue
from core.ownership import isolated_transcription_anchor, owns_transcription
from core.pipeline import confirm_empty_spelling, grade_template
from core.spelling import spelling_spec, spelling_verdict

BOX=[.30,.33,.48,.36]
OWN=[.335,.333,.435,.349]
NEXT=[.34,.371,.44,.389]
WIDE=[.28,.326,.49,.353]


def question(answer='word',key='q',box=BOX):
    return dict(id=key,label='1',group='p',page=1,type='单词拼写',prompt='Fill in',
                answer=answer,rubric='按词拼写',confirmed=True,write_box=box,layout_confirmed=True)


def row(text,verdict,**extra):
    return dict(id='q',page=1,transcription=text,literal_chars=list(text),verdict=verdict,
                uncertain=False,reason='确认',answer_bbox=BOX,mark_box=BOX,is_blank=False)|extra


class Pipeline122Tests(unittest.TestCase):
    def setUp(self):
        self.q=question()
        self.peer=question(key='next',box=[.30,.368,.48,.397])
        self.ref=np.full((1000,1000,3),255,np.uint8)
        self.scan=self.ref.copy()
        cv2.putText(self.scan,'word',(336,347),cv2.FONT_HERSHEY_SIMPLEX,.62,(0,0,0),2)
        cv2.putText(self.scan,'word',(341,384),cv2.FONT_HERSHEY_SIMPLEX,.62,(0,0,0),2)
        self.evidence={'q':dict(ink_bbox=OWN,ink_state='ink'),
                       'next':dict(ink_bbox=NEXT,ink_state='ink')}

    def test_missing_box_needs_isolated_supported_ink_and_wide_box_must_stay_on_row(self):
        peers=[self.q,self.peer]
        self.assertEqual(OWN,isolated_transcription_anchor(self.q,[.28,.32,.49,.36],peers,
                                                           self.evidence,self.scan,self.ref))
        self.assertIsNone(isolated_transcription_anchor(self.q,[.28,.32,.49,.40],peers,
                                                        self.evidence,self.scan,self.ref))
        self.assertTrue(owns_transcription(WIDE,self.q,peers,self.evidence,self.scan,self.ref))
        self.assertFalse(owns_transcription([.28,.32,.49,.40],self.q,peers,self.evidence,self.scan,self.ref))
        self.assertFalse(owns_transcription(NEXT,self.q,peers,self.evidence,self.scan,self.ref))
        self.assertIsNone(isolated_transcription_anchor(self.q,BOX,peers,self.evidence,self.ref,self.ref))

    def test_missing_review_box_keeps_transcription_but_explicit_neighbor_clears(self):
        q={**self.q,'id':'p-1'}
        peer={**self.peer,'id':'p-2'}
        both={'p-1':self.evidence['q'],'p-2':self.evidence['next']}
        local={**both,'p-2':{'ink_state':'no_ink'}}
        template={**encode(self.ref),'teacher_layout':'colour','clean_reference':encode(self.ref)}
        aligned=encode(self.scan)
        for reported,next_ink,read,expected in (
                (None,local,'word','word'),
                ('neighbor',both,'word','')):
            def response(config,prompt,images,ids,stage,record,*,grading=False):
                self.assertEqual(['p-1'],ids)
                # Use the image origin returned by the real crop builder.
                rect=viewport()
                relative=[(v-rect[i%2])/(rect[i%2+2]-rect[i%2]) for i,v in enumerate(NEXT)]
                return [dict(id='p-1',transcription=read,literal_chars=list(read),is_blank=False,uncertain=False,
                             geometry_uncertain=False,answer_bbox=relative if reported else None)],set()

            crop=[.26,.320,.53,.397] if reported else [.28,.32,.51,.36]
            def viewport():return crop
            with patch('core.ink.analyze_ink',return_value=next_ink), \
                    patch('core.pipeline.extend_review_crop',return_value=crop), \
                    patch('core.pipeline.read_group',side_effect=response):
                out=grade_template({'_grading_mode':'precise'},[q,peer],[template],
                             {'mapping':[1]},[195,270],lambda _:None,only_ids={'p-1'},
                             review_modes={'p-1':'arbiter'},prepared={1:(aligned,{})})['results'][0]
            self.assertEqual(out['transcription'],expected)
            if expected:self.assertTrue(out['local_transcription_anchor'])
            else:self.assertTrue(review_issue(out))

    def test_horizontal_edge_window_recovers_ink_without_crop_warning_for_blank_line(self):
        ref=self.ref.copy()
        cv2.line(ref,(304,355),(478,355),(30,30,30),2)
        scan=ref.copy()
        cv2.rectangle(scan,(425,335),(465,350),(0,0,0),2)
        crop=[.30,.32,.44,.36]
        grown,edge=crop_with_guard(scan,ref,self.q,[self.q],{},crop,edge_ink=True)
        self.assertTrue(edge)
        self.assertGreater(grown[2],.465)
        self.assertEqual(crop_with_guard(ref,ref,self.q,[self.q],{},crop,edge_ink=True),(crop,False))

    def test_blank_line_needs_clean_reference_and_no_novel_ink(self):
        ref=self.ref.copy()
        cv2.line(ref,(294,351),(480,351),(20,20,20),2)
        e={'ink_state':'uncertain'}
        self.assertTrue(confirm_empty_spelling(self.q,e,ref,ref,[self.q]))
        scan=ref.copy()
        cv2.line(scan,(340,331),(350,350),(168,168,168),2)
        self.assertFalse(confirm_empty_spelling(self.q,e,scan,ref,[self.q]))
        self.assertFalse(confirm_empty_spelling(self.q,e|{'ink_bbox':OWN},ref,ref,[self.q]))
        # Three pixels of feed drift on a long printed line are not a word.
        shifted=self.ref.copy()
        cv2.line(shifted,(297,353),(478,353),(20,20,20),2)
        flat={'ink_state':'ink','ink_bbox':[.301,.352,.479,.355]}
        self.assertTrue(confirm_empty_spelling(self.q,flat,shifted,ref,[self.q]))
        cv2.line(shifted,(358,341),(358,352),(170,170,170),2)
        self.assertFalse(confirm_empty_spelling(self.q,flat,shifted,ref,[self.q]))

    def test_open_response_same_wrong_rubric_even_with_words_or_period(self):
        q=question()|dict(type='开放问答',answer='wheel')
        for readings in (('Bike','Bike.','Bike.'),('I use the watch','I use watch','I use watch.')):
            f,s,t=[row(r,'incorrect') for r in readings]
            self.assertFalse(review_issue(_merge(f,s,q)[0]))
            self.assertEqual(reconcile_tie(f,f,s,t,q)[0]['verdict'],'incorrect')
            self.assertNotEqual(_merge(f,s|{'source_location_conflict':True},q)[1],'resolved')

    def test_low_similarity_double_wrong_for_same_retained_rewrite(self):
        q=question('basic')
        f,s,t=[row(r,'incorrect',revision_state='replaced',final_answer_bbox=BOX)
               for r in ('tever','lever','level')]
        self.assertEqual(_spelling_pair(f,s,q,None)['verdict'],'incorrect')
        self.assertEqual(reconcile_tie(f,f,s,t,q)[1],'resolved')
        self.assertIsNone(_spelling_pair(f,s|{'other_choice_box':BOX},q,None))
        self.assertIsNone(_spelling_pair(f,s|{'final_answer_bbox':NEXT},q,None))
        self.assertIsNone(_spelling_pair(f,s|{'transcription':'basix'},q,None))

    def test_wider_independent_windows_recover_truncated_ending_and_clearly_crossed_prefix(self):
        tight=[.29,.324,.428,.362]
        window=[.24,.315,.55,.37]
        for old,correct in (('machin','machine'),('simpl','simple'),('w nature','nature')):
            f=row(old,'needs_review',crop_suspect=True,read_box=tight,revision_state='replaced')
            s=row(correct,'correct',read_box=window,final_answer_bbox=BOX,revision_state='replaced')
            t=s.copy()
            winner,state=reconcile_tie(f,f,s,t,question(correct))
            self.assertEqual((winner['verdict'],state),('correct','resolved'))
            self.assertEqual(reconcile_tie(f,f,s,t|{'other_choice_box':NEXT,'final_answer_bbox':None},question(correct))[1],'uncertain')
        f=row('machine','needs_review',read_box=tight)
        disputed=row('macine','incorrect',read_box=window)
        self.assertTrue(review_issue(reconcile_tie(f,f,disputed,row('','needs_review',uncertain=True),question('machine'))[0]))

    def test_three_identical_spellings_only_clear_isolated_in_place_flag(self):
        f=row('easier','needs_review',revision_state='in_place',uncertain=True)
        s=row('easier','correct')
        self.assertEqual(reconcile_tie(f,f,s,f,question('easier'))[1],'resolved')
        self.assertEqual(reconcile_tie(f,f,s,f|{'note':'两个仍保留'},question('easier'))[1],'uncertain')
        blank=row('','incorrect',revision_state='cancelled',is_blank=True)
        kept,state=_merge(f,blank,question('easier'))
        self.assertTrue(review_issue(kept))
        self.assertEqual(state,'conflict')
        choice=question('C')|dict(type='单项选择',rubric='仅选择 C')
        uncertain=row('B','needs_review',uncertain=True,revision_state='in_place')
        self.assertTrue(review_issue(reconcile_tie(uncertain,uncertain,row('B','incorrect'),
                                                row('BA','needs_review',uncertain=True),choice)[0]))

    def test_outer_punctuation_does_not_change_letters_or_allow_two_answers(self):
        for raw,key in [('basic.','basic'),(',lever','lever'),("nature'",'nature'),("'nature",'nature')]:
            q=question(key)
            self.assertEqual(spelling_verdict(q,row(raw,'needs_review'),spelling_spec(q),True)['verdict'],'correct')
        q=question('wheelchairs')
        f=row('wheelchair s','needs_review')
        s=row('wheelchails','incorrect')
        self.assertTrue(review_issue(_merge(f,s,q)[0]))
        self.assertEqual(spelling_verdict(q,row('wheel,chairs','needs_review'),spelling_spec(q),True)['verdict'],'needs_review')


    @unittest.skipUnless(os.environ.get('GRADEDESK_U5_122_SAMPLE'),'需要本地 U5 真实样卷项目')
    def test_saved_real_blank_rules_and_protected_contradictions(self):
        from core.batching import latest_runs
        from core.geometry import decode
        from core.ink import analyze_ink, ink_reference_page
        from core.project_store import load_project

        project=load_project(os.environ['GRADEDESK_U5_122_SAMPLE'])
        batch=next(b for b in project['batches'] if b['name']=='批次1203_1249')
        runs=[run for _,run in sorted(latest_runs(project,batch['id']).items())]
        questions=project['questions']
        by_id={q['id']:q for q in questions}
        ref=decode(ink_reference_page(project['blank'][0]))
        for number,labels in ((9,('Q1-6','Q1-7','Q1-8')),(16,('Q1-8',)),(24,('Q1-8',))):
            run=runs[number-1]
            scan=decode(run['review_pages']['1'])
            evidence=analyze_ink(ref,scan,questions,run['registrations']['1'])
            for label in labels:
                key='P1:P1-'+label
                with self.subTest(paper=number,question=label):
                    self.assertTrue(confirm_empty_spelling(by_id[key],evidence[key],scan,ref,questions))
        for number,label,expected in ((12,'Q1-7','correct'),(12,'Q1-8','correct'),
                                      (17,'Q1-7','needs_review'),(24,'Q3-1','needs_review'),
                                      (32,'Q2-5','correct'),(32,'Q2-6','needs_review')):
            key='P1:P1-'+label
            run=runs[number-1]
            current=next(row for row in run['results'] if row['id']==key)
            item=run['dual_review']['items'][key]
            third=run['precision_review']['items'][key]['third']
            settled,state=reconcile_tie(current,item['first'],item['second'],third,by_id[key])
            with self.subTest(paper=number,question=label):
                self.assertEqual(settled['verdict'],expected)
