import copy
import json
from threading import Barrier
import unittest
from unittest.mock import patch

import numpy as np

from core.geometry import decode, encode
from core.roster_matcher import (_maximize, _number, apply_roster_results, local_read, match_roster, read_headers)
from core.scan_alignment import roster_front


class RosterMatcherTest(unittest.TestCase):
    def setUp(self):
        self.students = [
            dict(id='one',number='01',name='王小明'),
            dict(id='two',number='02',name='林梓轩'),
            dict(id='three',number='03',name='周晨雨'),
        ]

    def test_closed_roster_with_homophones_out_of_order_and_missing(self):
        readings = {
            6:dict(raw_name='林子轩',confidence='high'),
            2:dict(raw_name='王小名',raw_student_no='001',confidence='high'),
            0:dict(raw_name='',confidence='low'),
            3:dict(raw_name='名册外',confidence='high'),
        }
        result = match_roster(readings,self.students,reserved={'three'})
        self.assertEqual([result[i]['student_id'] for i in readings],['two','one',None,None])
        self.assertEqual(result[0]['status'],'unnamed')
        no_name = match_roster({0:dict(raw_student_no='01',confidence='high')},self.students)[0]
        self.assertEqual((no_name['student_id'],no_name['status']),('one','matched'))
        self.assertEqual(no_name['candidates'][0][0],'one')

    def test_global_assignment_and_conflicting_duplicate(self):
        self.assertEqual(_maximize([[90,86,0,0],[100,0,0,0]]),[1,0])
        reading = dict(raw_name='王小明',confidence='high')
        result = match_roster({0:reading,1:reading},self.students)
        self.assertEqual({r['student_id'] for r in result.values()},{None})
        self.assertEqual(result[1]['candidates'][0][0],'one')
        result = match_roster({0:dict(raw_name='王小明',raw_student_no='2',confidence='high')},self.students)
        self.assertEqual(result[0]['status'],'identity_conflict')

    def test_backfill_never_mutates_grading_or_locked_identity(self):
        batch = dict(id='batch',classroom=dict(id='c'),absent_student_ids=['three'])
        project = dict(submissions=[
            dict(batch_id='batch'),
            dict(batch_id='batch',student_id='one',student_name='王小明',student_binding_locked=True),
            dict(batch_id='batch',student_binding_locked=True,student_match_status='skipped'),
        ], runs=[dict(results=[dict(verdict='correct',reviewed=True,teacher_verdict=True,
                                    manual_mark=True,mark_box=[.2,.3,.4,.5])])],
            calibrations={'batch':{'offset':[1,2]}})
        original = copy.deepcopy(project)
        classroom = dict(id='c',students=self.students)
        readings = {0:dict(raw_name='林子轩',confidence='high'),
                    1:dict(raw_name='周晨雨',confidence='high'),
                    2:dict(raw_name='林梓轩',confidence='high')}
        matches = apply_roster_results(project,batch,classroom,readings,refresh_unlocked=True)
        self.assertEqual(list(matches),[0])
        self.assertEqual(project['submissions'][0]['student_id'],'two')
        self.assertEqual(project['submissions'][1:],original['submissions'][1:])
        for key in ('runs','calibrations'):
            self.assertEqual(project[key],original[key])
        self.assertEqual(apply_roster_results(project,batch,classroom,readings),{})

    def test_header_bounds_parallel_in_offline_mode(self):
        pixels = np.zeros((100,200,3),np.uint8)
        pixels[10:30,40:100] = 248
        image = encode(pixels)
        sub = {'mapping':[2,1],'pages':[encode(np.zeros_like(pixels)),image]}
        template = {**image,'header_box':[.2,.1,.5,.3]}
        self.assertEqual(decode(roster_front(template,sub,(),aligned=image)).shape,(20,60,3))
        self.assertEqual(decode(roster_front(None,sub,())).shape,(14,200,3))
        barrier = Barrier(2,timeout=3)
        def reader(header):
            self.assertEqual(decode(header).shape,(20,60,3))
            barrier.wait()
            return dict(raw_name='林子轩',confidence='high')
        with patch('core.engine.call_model') as remote:
            got = read_headers([(0,sub),(1,sub)],template,(),{0:image,1:image},local_ocr=reader)
            self.assertEqual(list(got),[0,1])
            remote.assert_not_called()

    def test_local_ocr_can_read_adjacent_field(self):
        rows = [
            dict(text='姓名：',score=.99,box=[.1,.3,.17,.5]),
            dict(text='林梓轩',score=.96,box=[.18,.31,.29,.49]),
            dict(text='学号 02',score=.97,box=[.5,.3,.7,.5]),
        ]
        with patch('core.auto_layout.ocr_rows',return_value=rows):
            result = local_read({})
        self.assertEqual(result,dict(raw_name='林梓轩',raw_student_no='02',confidence='high'))


    def test_old_batch_button_reads_both_mode_values(self):
        from types import SimpleNamespace
        import tkinter as tk
        from tkinter import ttk
        from unittest.mock import Mock
        from core.learning_ui import pairing_dialog

        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.addCleanup(root.destroy)
        root.withdraw()
        batch = {'id':'batch'}
        classroom = {'name':'离线测试班','students':self.students}
        submit = {'name':'001','batch_id':'batch','mapping':[],'pages':[]}
        app = SimpleNamespace(root=root,project={'submissions':[submit]},
                              start_roster_matching=Mock())
        def tree(parent,columns,headers,widths):
            return ttk.Treeview(parent,columns=columns)
        app.tree = tree
        pairing_dialog(app,batch,classroom,auto_open=True)

        def widgets(parent):
            for child in parent.winfo_children():
                yield child
                yield from widgets(child)
        dialog = next(w for w in root.winfo_children() if isinstance(w,tk.Toplevel))
        mode = next(w for w in widgets(dialog) if isinstance(w,ttk.Combobox) and int(w.cget('width'))==22)
        start = next(w for w in widgets(dialog) if isinstance(w,ttk.Button) and w.cget('text')=='自动补配名单')
        start.invoke()
        mode.current(1)
        start.invoke()
        self.assertEqual([event.kwargs['refresh_unlocked'] for event in app.start_roster_matching.call_args_list],
                         [False,True])
        self.assertTrue(all(call.kwargs['online'] for call in app.start_roster_matching.call_args_list))


    def test_number_normalization_direct_binding_and_conflict(self):
        students=[dict(id='five',number='202405',name='林梓轩'),
                  dict(id='fifteen',number='202415',name='徐明洋'),
                  dict(id='twelve',number='12号',name='林子萱')]
        for raw in ('05号','5号','No.05','5','—⑤—','０５'):
            with self.subTest(raw=raw):
                self.assertEqual(_number(raw),'5')
                for name in ('','林?'):
                    got=match_roster({0:dict(raw_student_no=raw,raw_name=name)},students)[0]
                    self.assertEqual((got['student_id'],got['status']),('five','matched'))
        self.assertEqual(_number('没有学号'),'')
        self.assertEqual(_number('000'),'0')
        self.assertEqual(_number('No.12'),'12')
        readings={0:dict(raw_student_no='05号'),1:dict(raw_student_no='No.05',raw_name='林梓轩')}
        results=match_roster(readings,students)
        self.assertEqual([r['status'] for r in results.values()],['number_conflict','number_conflict'])
        self.assertTrue(all(r['student_id'] is None for r in results.values()))
        results=match_roster({0:dict(raw_student_no='5号'),1:dict(raw_student_no='202405')},students)
        self.assertTrue(all(r['status']=='number_conflict' for r in results.values()))
        class_with_tie=students+[dict(id='also_five',number='212405',name='刘子涵')]
        self.assertIsNone(match_roster({0:dict(raw_student_no='05号')},class_with_tie)[0]['student_id'])

    def test_names_reconsider_remaining_roster_and_check_high_confidence_conflict(self):
        students=[dict(id='assigned',number='1',name='林子轩'),
                  dict(id='phonetic',number='2',name='林梓萱'),
                  dict(id='short',number='3',name='赵小雨'),
                  dict(id='two_chars',number='4',name='徐明洋')]
        readings={3:dict(raw_name='小雨'),9:dict(raw_name='徐明杨'),
                  1:dict(raw_name='林子轩'),8:dict(raw_student_no='No.01')}
        actual=match_roster(readings,students)
        self.assertEqual({i:r['student_id'] for i,r in actual.items()},
                         {3:'short',9:'two_chars',1:'phonetic',8:'assigned'})
        clear=dict(raw_name='赵小雨',raw_student_no='1',confidence='high')
        result=match_roster({0:clear},students)[0]
        self.assertEqual((result['student_id'],result['status']),(None,'identity_conflict'))
        self.assertEqual({sid for sid,_ in result['candidates']},{'assigned','short'})
        result=match_roster({0:{**clear,'name_confidence':'medium'}},students)[0]
        self.assertEqual(result['student_id'],'assigned')

    def test_configured_online_reader_runs_before_high_quality_local_ocr_and_keeps_logs_private(self):
        from unittest.mock import Mock
        pixels=encode(np.full((100,200,3),255,np.uint8))
        sub={'mapping':[1],'pages':[pixels]}
        config=dict(url='https://vision.invalid/v1',model='vision',key='test')
        output=json.dumps(dict(raw_name='王小明',raw_student_no='No.05',name_confidence='high'),
                          ensure_ascii=False)
        local=Mock(return_value=dict(raw_student_no='99',confidence='high'))
        logs=[]
        with patch('core.engine.call_model',return_value=(output,dict(output=output,seconds=.03))) as remote:
            got=read_headers([(0,sub)],None,(),{},remote=config,local_ocr=local,record=logs.append)
        self.assertEqual(got[0][0]['raw_student_no'],'No.05')
        self.assertEqual(len(remote.call_args.args[2]),1)
        self.assertIn('No.12',remote.call_args.args[0]['_system_prompt'])
        self.assertNotIn('王小明',remote.call_args.args[1])
        self.assertNotIn('王小明',json.dumps(logs,ensure_ascii=False))
        self.assertNotIn('output',logs[0])
        local.assert_not_called()


    def test_workflow_default_routes_a_completed_batch_to_online_ocr(self):
        from queue import Queue
        from unittest.mock import Mock
        from core.workflow import Workflow
        pixels=encode(np.full((100,200,3),255,np.uint8))
        batch=dict(id='batch',classroom={'id':'class1'})
        classroom=dict(id='class1',students=self.students)
        run=dict(submission=0,revision=1,results=[dict(reviewed=True,verdict='correct',
                                                      manual_mark=True,mark_box=[.1,.2,.3,.4])])
        project=dict(batches=[batch],revision=1,questions=[],blank=[],
                     records=[],runs=[run],settings={'roster_online_hosts':['vision.invalid']},
                     submissions=[dict(batch_id='batch',mapping=[1],pages=[pixels])])
        app=Workflow()
        app.project=project
        app.events=Queue()
        app.status=Mock()
        app.refresh=Mock()
        app.checkpoint=Mock()
        app.class_register=Mock()
        app.class_register.list.return_value=[classroom]
        app.config=Mock(return_value=dict(url='https://vision.invalid/v1',model='vision',key='test'))
        original=copy.deepcopy(run)
        response=json.dumps({'raw_name':'','raw_student_no':'No.01'})
        with patch('core.engine.call_model',return_value=(response,{})) as remote:
            self.assertTrue(app.start_roster_matching(batch,classroom))
            event,finish,*args=app.events.get(timeout=5)
            self.assertEqual(event,'roster_done')
            finish(*args)
            remote.assert_called_once()
        self.assertEqual(project['submissions'][0]['student_id'],'one')
        self.assertEqual(project['runs'],[original])
