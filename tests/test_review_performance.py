import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock,patch

from core.project_store import clear_review_edits,load_project,new_project,review_file_signature,write_json_atomic,write_project,write_review_edits


class ReviewPerformanceTest(unittest.TestCase):
    def _gesture(self,row):
        pane=SimpleNamespace(selected=row,drag=('move',.22,.23,list(row['mark_box'])),w=500,h=800,
                             offset=lambda:(0,0),draw=Mock(),draw_mark=Mock(),save_edits=Mock(),
                             can=Mock(canvasx=lambda x:x,canvasy=lambda y:y))
        return pane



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

