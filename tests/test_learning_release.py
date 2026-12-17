import json
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import fitz
import numpy as np

from app import App
from core.classrooms import ClassRegister, pair_in_order
from core.dual_review import validate_connection
from core.engine import call_model
from core.geometry import decode, encode
from core.grading_modes import FLASH_URL, connections
from core.learning import (CONTEXT, ERROR_TAGS, FORMAT, GRAMMAR, PAPER_SIZES, SPELLING,
                           assignment_snapshot, initial_error_tag, trends, write_error_book, write_learning_csv)
from core.pipeline import grade_template
from core.privacy import diagnostics, name_pattern
from core.project_store import load_project, new_project, write_project
from core.workflow import Workflow


class ReleaseTests(unittest.TestCase):
    def test_checkpoint_recover_and_save_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            app=SimpleNamespace(path=None,project=new_project(),sync_settings=Mock(),locked=lambda:False,
                                autosave_path=root/'autosave.gradedesk.json',status=Mock(),load_into_app=Mock())
            app.project['notes']='未保存'
            Workflow.checkpoint(app)
            self.assertEqual(load_project(app.autosave_path)['notes'],'未保存')
            with patch('app.messagebox.showerror'):
                self.assertFalse(App.save_to(app,app.autosave_path))
            self.assertTrue(app.autosave_path.exists())
            draft=SimpleNamespace(path=None,project=new_project(),autosave_path=app.autosave_path,
                                  status=Mock(),load_into_app=Mock())
            with patch('app.messagebox.askyesno',return_value=True):
                App.recover_draft(draft)
            self.assertEqual(draft.load_into_app.call_args.args[0]['notes'],'未保存')
            target=root/'lesson.gradedesk.json'
            self.assertTrue(App.save_to(app,target))
            self.assertFalse(app.autosave_path.exists())
            app.project['notes']='覆盖'
            app.save_to=lambda path:App.save_to(app,path)
            app.save_as=Mock()
            self.assertTrue(App.save(app))
            app.save_as.assert_not_called()
            self.assertEqual(load_project(target)['notes'],'覆盖')
            with patch('core.project_store.os.replace',side_effect=OSError('写入失败')):
                with self.assertRaises(OSError):write_project(target,{'notes':'不完整'})
            self.assertEqual(load_project(target)['notes'],'覆盖')
            self.assertEqual(list(root.iterdir()),[target])
            old=root/'old.json'
            old.write_text('{"version":1,"blank":[],"questions":[]}',encoding='utf-8-sig')
            self.assertEqual(load_project(old)['drafts'],[])

    def test_official_one_key_modes(self):
        for mode in ('fast','precise'):
            g,r,scope=connections({'timeout_seconds':90},'one-key','','',mode,official=True)
            for profile in [g,r]+([g['_tie_breaker']] if mode=='precise' else []):
                self.assertEqual((profile['url'],profile['key']),(FLASH_URL,'one-key'))
                validate_connection(profile,'官方连接')
            self.assertNotEqual(g['model'],r['model'])
            self.assertEqual(scope,'risk' if mode=='precise' else 'issues')

    def test_pairing_skips_absence_keeps_manual_and_anonymous(self):
        roster=[{'id':k,'number':n,'name':k} for k,n in [('c','10'),('a','01'),('b','2'),('d','11'),('e','')]]
        self.assertEqual(pair_in_order([1,2,3,4],roster,{'b'},{2:None,4:'c'}),
                         {1:'a',2:None,3:'d',4:'c'})

    def test_model_request_and_diagnostics_do_not_include_roster_metadata(self):
        name='测试小云'
        config={'url':'https://models.example','model':'test','_privacy_names':name_pattern([name])}
        with patch('core.engine._call_model_network',return_value=('{}',{})) as transport:
            call_model(config,'题干提到了测试 小云',[{'image':'YWJj','name':f'{name}.pdf',
                       'tag':f'本地标签 {name}','student_name':name,'student_id':'private-student-key'}])
        _,prompt,pages=transport.call_args.args
        self.assertNotIn(name,prompt+json.dumps(pages,ensure_ascii=False))
        self.assertNotIn('private-student-key',json.dumps(pages))
        result=diagnostics([dict(stage=name,request_id=name,error=name,output=name,
                     usage={'total_tokens':3,'extra':name},provider=name,seconds=1)])
        self.assertNotIn(name,json.dumps(result,ensure_ascii=False))
        self.assertEqual(result['records'][0]['usage'],{'total_tokens':3})

    def test_actual_outbound_aligned_image_masks_header(self):
        image=np.full((200,160,3),255,dtype=np.uint8);image[:15,:]=25
        q=dict(id='q',label='1',page=1,type='简答',prompt='题干',answer='key',rubric='规则',confirmed=True,
               write_box=[.3,.3,.6,.45],bbox=[.3,.3,.6,.45])
        page=encode(image)
        blank=encode(np.full_like(image,255))
        reg={'matrix':[[1,0,0],[0,1,0]],'scan_size':[160,200]}
        def read(config,prompt,pages,ids,stage,record,grading=False):
            if not grading:
                self.assertTrue(pages)
                self.assertEqual(int(decode(pages[-1])[:17].min()),255)
            return [],set(ids)
        with patch('core.pipeline.read_group',side_effect=read) as reader:
            # Missing current write box forces the existing whole-page fallback.
            q.pop('write_box');q.pop('bbox')
            with patch('core.pipeline.seed_layout',side_effect=lambda qs:qs):
                grade_template({'_privacy_names':None,'_privacy_bands':(10,0,0,0)},[q],[blank],
                               {'mapping':[1]},[195,270],lambda _:None,prepared={1:(page,reg)})
            self.assertTrue(any(not call.kwargs.get('grading') and len(call.args[2])==2 for call in reader.call_args_list))
        self.assertEqual(int(decode(page)[0,0,0]),25)

    def test_archive_idempotency_and_exports(self):
        labels=[('单词拼写',False,SPELLING),('比较级',False,GRAMMAR),
                ('阅读理解',False,CONTEXT),('词义选择',True,FORMAT)]
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            db=root/'classrooms.sqlite3'
            # Start with the schema shipped before learning archives.
            with closing(sqlite3.connect(db)) as conn, conn:
                conn.execute("CREATE TABLE classes(id TEXT PRIMARY KEY,name TEXT COLLATE NOCASE UNIQUE NOT NULL,archived INTEGER NOT NULL DEFAULT 0,students TEXT NOT NULL DEFAULT '[]')")
            repo=ClassRegister(db);cid=repo.save_name('示例班')
            repo.replace_students(repo.list()[0],[{'id':'p','number':'1','name':'示例学生'}]);cls=repo.list()[0]
            batch={'id':'batch-1','classroom':{'id':cid}}
            questions=[];results=[]
            for i,(kind,blank,tag) in enumerate(labels):
                q={'id':f'q{i}','page':1,'type':kind,'prompt':f'请完成原题 {i}', 'answer':'answer'}
                r={'id':q['id'],'page':1,'transcription':'awnser','verdict':'incorrect','is_blank':blank,'reviewed':True}
                self.assertEqual(initial_error_tag(q,r),tag)
                questions.append(q);results.append(r)
            questions.append({'id':'pending','page':1})
            p=new_project()
            p.update(questions=questions,batches=[batch],submissions=[{'batch_id':batch['id'],'student_id':'p','mapping':[1]},
                    {'batch_id':batch['id'],'mapping':[1]}],runs=[{'submission':0,'revision':0,'results':results}])
            a,rows,counts=assignment_snapshot(p,batch,cls,'第一份','2026-11-12')
            self.assertEqual((counts['pending'],counts['unbound']),(1,1))
            self.assertEqual(repo.archive_batch(a,batch['id'],rows),4)
            repo.set_error_tag(repo.learning_records(cid)[0],CONTEXT)
            repo.archive_batch(a,batch['id'],rows)
            self.assertEqual(len(repo.learning_records(cid)),4)
            self.assertEqual(repo.learning_records(cid)[0]['error_tag'],CONTEXT)
            updated=dict(rows[0],verdict='correct',error_tag='',transcription='answer')
            repo.archive_batch(a,batch['id'],[updated,*rows[1:]])
            second=dict(a,assignment_id='second',project_id='different-project',name='第二份',date='2026-11-19')
            repo.archive_batch(second,'batch-2',[updated])
            saved=repo.learning_records(cid,'p')
            self.assertEqual(len(saved),5)
            self.assertEqual(len(list(trends(saved))),len(ERROR_TAGS)*2)
            csv_path=root/'errors.csv'
            write_learning_csv(csv_path,saved,'示例学生')
            self.assertIn('已审核题次',csv_path.read_text(encoding='utf-8-sig'))
            for paper,size in PAPER_SIZES.items():
                path=root/(paper+'.pdf')
                write_error_book(path,saved,'示例学生',size)
                with fitz.open(path) as pdf:
                    self.assertAlmostEqual(pdf[0].rect.width*25.4/72,size[0],places=3)
                    self.assertIn('订正',pdf[0].get_text())
                    self.assertIn('原错答',pdf[0].get_text())
                    self.assertEqual(pdf[0].get_images(),[])

