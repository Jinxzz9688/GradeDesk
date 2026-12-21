import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from core.project_store import clear_review_edits,load_project,new_project,review_file_signature,write_json_atomic,write_project,write_review_edits
from core.review import ReviewPane


class ReviewPerformanceTest(unittest.TestCase):
    def _gesture(self,row):
        pane=SimpleNamespace(selected=row,drag=('move',.22,.23,list(row['mark_box'])),w=500,h=800,
                             offset=lambda:(0,0),draw=Mock(),draw_mark=Mock(),save_edits=Mock(),
                             can=Mock(canvasx=lambda x:x,canvasy=lambda y:y))
        return pane

    def test_moving_only_moves_one_canvas_tag_and_commit_once(self):
        row=dict(id='a',verdict='incorrect',mark_box=[.2,.2,.25,.25],reviewed=True)
        pane=self._gesture(row)
        for i in range(1,21):
            ReviewPane.motion(pane,SimpleNamespace(x=110+i,y=184+i))
        self.assertEqual(pane.can.move.call_count,20)
        self.assertTrue(all(call.args[0]==f'mark_{id(row)}' for call in pane.can.move.call_args_list))
        pane.draw.assert_not_called()
        pane.save_edits.assert_not_called()
        self.assertTrue(row['manual_mark'])
        ReviewPane.release(pane,None)
        pane.draw.assert_called_once_with(marks=(row,))
        pane.save_edits.assert_called_once_with(row)

    def test_click_without_motion_does_not_save(self):
        row=dict(id='a',verdict='correct',mark_box=[.2,.2,.25,.25],reviewed=True)
        pane=self._gesture(row)
        ReviewPane.release(pane,None)
        pane.save_edits.assert_not_called()
        self.assertTrue(row['reviewed'])

    def test_review_edit_recovers_without_rewriting_project_base(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'work.gradedesk.json'
            case=new_project()
            row=dict(id='q',verdict='correct',mark_box=[.1,.2,.3,.4],reviewed=False)
            other=dict(id='neighbor',verdict='correct',reviewed=False)
            run=dict(submission=0,revision=0,time='test',results=[row,other])
            case['runs']=[run]
            write_project(path,case)
            base=review_file_signature(path)
            row.update(verdict='incorrect',reviewed=True,manual_mark=True,mark_box=[.3,.4,.5,.6])
            write_review_edits(path,case,run,[row],expected_base=base)
            self.assertEqual(review_file_signature(path),base)
            self.assertEqual(json.loads(path.read_text(encoding='utf8'))['runs'][0]['results'][0]['verdict'],'correct')
            current=load_project(path)
            self.assertEqual(current['runs'][0]['results'],[row,other])
            write_project(path,current)
            self.assertEqual(load_project(path)['runs'][0]['results'],[row,other])
            with self.assertRaises(OSError):
                write_review_edits(path,case,run,[row],expected_base=base)
            clear_review_edits(path)
            self.assertFalse(path.with_name(path.name+'.review.json').exists())


    def test_resize_updates_existing_canvas_coordinates(self):
        for verdict in ('correct','incorrect','needs_review'):
            previous=[.2,.2,.25,.25]
            row=dict(id='a',verdict=verdict,mark_box=[.18,.19,.29,.28])
            pane=SimpleNamespace(w=500,h=800,can=Mock())
            ReviewPane.resize_mark(pane,row,previous,0,0)
            tag=f'mark_{id(row)}'
            for verb in ('create_line','create_oval','create_rectangle','create_text','delete'):
                getattr(pane.can,verb).assert_not_called()
            outline=next(call.args[1:] for call in pane.can.coords.call_args_list if call.args[0]==tag+'_outline')
            self.assertEqual(tuple(round(v) for v in outline),(90,152,145,224))
            if verdict=='correct':
                pane.can.scale.assert_called_once()
                self.assertEqual(pane.can.scale.call_args.args[0],tag+'_ink')
            else:
                self.assertEqual(pane.can.coords.call_args_list[0].args[0],tag+'_ink')

    def test_onedrive_mtime_only_restores_and_accumulates_review_edits(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'work.gradedesk.json'
            case=new_project()
            case.update(project_id='known-project',revision=4)
            rows=[dict(id=str(i),verdict='correct',reviewed=False) for i in range(2)]
            run=dict(submission=0,revision=4,time='test',results=rows)
            case['runs']=[run]
            write_project(path,case)
            base=review_file_signature(path,case)
            rows[0].update(verdict='incorrect',reviewed=True,manual_mark=True)
            write_review_edits(path,case,run,[rows[0]],expected_base=base)
            stat=path.stat()
            os.utime(path,ns=(stat.st_atime_ns,stat.st_mtime_ns+4_000_000_000))
            self.assertEqual(load_project(path)['runs'][0]['results'][0],rows[0])
            rows[1]['reviewed']=True
            updated=write_review_edits(path,case,run,[rows[1]],expected_base=base)
            self.assertNotEqual(updated['mtime_ns'],base['mtime_ns'])
            self.assertEqual(updated['sha256'],base['sha256'])
            self.assertEqual((updated['project_id'],updated['revision']),('known-project',4))
            self.assertEqual(load_project(path)['runs'][0]['results'],rows)
            sidecar=path.with_name(path.name+'.review.json')
            self.assertEqual(json.loads(sidecar.read_text(encoding='utf-8'))['base'],updated)

    def test_same_size_external_change_warns_and_preserves_journal(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'work.gradedesk.json'
            case=new_project()
            case.update(project_id='proj',revision=1,notes='old')
            row=dict(id='q',verdict='correct')
            run=dict(submission=0,revision=1,results=[row])
            case['runs']=[run]
            write_project(path,case)
            base=review_file_signature(path,case)
            row['verdict']='incorrect'
            write_review_edits(path,case,run,[row],expected_base=base)
            raw=path.read_bytes()
            path.write_bytes(raw.replace(b'"old"',b'"new"'))
            self.assertEqual(path.stat().st_size,base['size'])
            notice=[]
            self.assertEqual(load_project(path,review_notice=notice.append)['runs'][0]['results'][0]['verdict'],'correct')
            self.assertTrue(notice)
            with self.assertRaises(OSError):
                write_review_edits(path,case,run,[row],expected_base=base)
            journal=path.with_name(path.name+'.review.json')
            previous=journal.read_bytes()
            from app import App
            from core.workflow import Workflow
            app=SimpleNamespace(path=str(path),project=case,_review_file_baseline=base,
                                autosave_path=path.with_name('autosave.gradedesk.json'),
                                sync_settings=Mock(),status=Mock())
            with patch('app.messagebox.showerror') as notice:
                self.assertFalse(App.save_to(app,path))
                notice.assert_called_once()
            with self.assertRaises(OSError):
                Workflow.checkpoint(app)
            self.assertEqual(path.read_bytes(),raw.replace(b'"old"',b'"new"'))
            self.assertEqual(journal.read_bytes(),previous)
            app._review_file_baseline=review_file_signature(path)
            with patch('app.messagebox.showerror') as notice:
                self.assertFalse(App.save_to(app,path))
                notice.assert_called_once()
            self.assertEqual(journal.read_bytes(),previous)

    def test_matching_117_journal_is_read_and_upgraded(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'old.gradedesk.json'
            case=new_project()
            case.update(project_id='old-project',revision=2)
            row=dict(id='q',verdict='correct',reviewed=False)
            run=dict(submission=0,revision=2,time='test',model='test',results=[row])
            case['runs']=[run]
            write_project(path,case)
            base=review_file_signature(path,case)
            journal=path.with_name(path.name+'.review.json')
            row.update(verdict='incorrect',reviewed=True)
            write_json_atomic(journal,{'version':1,'base':[base['size'],base['mtime_ns']],
                                  'runs':{'0':{'identity':[0,2,'test','test',None],'rows':{'q':row}}}})
            self.assertEqual(load_project(path)['runs'][0]['results'][0],row)
            write_review_edits(path,case,run,[row],expected_base=base)
            self.assertEqual(json.loads(journal.read_text(encoding='utf-8'))['version'],2)

    def test_save_as_clears_only_old_edits_in_new_copy(self):
        from app import App
        for outstanding in (False,True):
            with self.subTest(outstanding=outstanding),TemporaryDirectory() as directory:
                root=Path(directory)
                old=root/'old.gradedesk.json'
                new=root/'new.gradedesk.json'
                case=new_project()
                row=dict(id='q',verdict='correct')
                run=dict(submission=0,revision=0,results=[row])
                case['runs']=[run]
                write_project(old,case)
                base=review_file_signature(old,case)
                row['verdict']='incorrect'
                write_review_edits(old,case,run,[row],expected_base=base)
                if outstanding:
                    row['verdict']='correct'
                app=SimpleNamespace(path=str(old),project=case,_review_file_baseline=base,
                                    autosave_path=root/'autosave.gradedesk.json',sync_settings=Mock(),status=Mock())
                self.assertTrue(App.save_to(app,new))
                self.assertEqual(load_project(new)['runs'][0]['results'][0],row)
                self.assertEqual(old.with_name(old.name+'.review.json').exists(),outstanding)
                self.assertEqual(load_project(old)['runs'][0]['results'][0]['verdict'],
                                 'incorrect' if outstanding else 'correct')
