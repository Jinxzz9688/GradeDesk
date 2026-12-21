import copy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import fitz
import numpy as np

from core.answers import backfill_curriculum, generate_answers
from core.classrooms import ClassRegister
from core.curriculum import GRADE_BANDS, LEVELS, normalize_atoms, normalize_tags
from core.curriculum_ui import commit_metadata
from core.geometry import encode
from core.image_store import asset_directory, image_bytes
from core.learning import analyze_spelling_error, assignment_snapshot
from core.learning_atoms import atom_evidence, atom_mastery, weighted_mastery
from core.project_store import load_project, new_project, write_project, write_json_atomic
from core.targeted_practice import (dictation_items, generate_practice, practice_prompt, practice_targets,
                                    write_practice_pdf, write_practice_project, write_profile_html)

TAGS=dict(grade_band=GRADE_BANDS[1],competency='语言能力-习得与建构',skill_domain='词汇运用',
          sub_skill='单词拼写',cognitive_level=LEVELS[0],theme='人与社会')
WORD=dict(atom_type='word_spelling',atom_key='word:bridge',label='拼写 bridge',target_word='bridge',
          distractor_traps={},dictation_hint='桥 bridge')
GRAMMAR=dict(atom_type='grammar_point',atom_key='grammar:irregular_past',label='一般过去时不规则动词',
             target_word='',distractor_traps={'A':'误用动词原形'})


def question(**kwargs):
    return dict(id='q1',page=1,label='1',type='单词拼写',prompt='听写',answer='bridge',rubric='拼写符合答案',
                confirmed=True,needs_context=False,write_box=[.2,.2,.5,.3],bbox=[.2,.2,.5,.3],**kwargs)


def result(correct=False):
    return dict(id='q1',verdict='correct' if correct else 'incorrect',
                reviewed=True,page=1,transcription='bridge' if correct else 'birdge',
                manual_mark=True,mark_box=[.24,.21,.4,.29])


def project_fixture():
    project=new_project()
    img=encode(np.full((24,30,3),255,dtype=np.uint8))
    project.update(project_id='test',revision=7,questions=[question()],
                   blank=[img],submissions=[dict(batch_id='b1',student_id='s1',mapping=[1],pages=[img])],
                   runs=[dict(submission=0,revision=7,results=[result()],review_pages={'1':img})])
    return project


class CurriculumTests(unittest.TestCase):
    def test_normalization_and_model_generated_without_extra_request(self):
        raw=question(curriculum_tags={**TAGS,'grade_band':'二级（5–6年级）'},
                     knowledge_atoms=[WORD,{**WORD,'atom_key':'WRONG:BRIDGE'},GRAMMAR,{'atom_key':123}])
        with patch('core.engine.call_model',return_value=(json.dumps({'questions':[raw]}),{})) as call:
            actual=generate_answers({},'原提示',[{}],1,lambda _:None)['questions'][0]
        call.assert_called_once()
        self.assertIn('curriculum_tags',call.call_args.args[1])
        self.assertEqual(actual['curriculum_tags'],TAGS)
        self.assertEqual([a['atom_key'] for a in actual['knowledge_atoms']],['word:bridge','grammar:past_simple_irregular'])
        self.assertEqual(actual['answer'],'bridge')
        self.assertEqual(normalize_tags({'skill_domain':'随意类型'}),{})
        self.assertEqual(normalize_atoms([{'atom_type':{}}]),[])

    def test_backfill_v2_changes_only_annotations_and_never_rewrites_assets(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'project.gradedesk.json'
            original=project_fixture()
            write_project(path,original)
            before=copy.deepcopy(load_project(path))
            state=load_project(path)
            asset_stats={f.name:(f.stat().st_mtime_ns,f.read_bytes()) for f in asset_directory(path).iterdir()}
            response={'items':[dict(id='q1',curriculum_tags=TAGS,knowledge_atoms=[WORD],
                                    answer='WRONG',write_box=[0,0,1,1],verdict='correct')]}
            with patch('core.engine.call_model',return_value=(json.dumps(response),{})) as model:
                updates=backfill_curriculum({},state['questions'],lambda _:None,GRADE_BANDS[1])
            self.assertEqual(model.call_args.args[2],[])
            app=SimpleNamespace(project=state,checkpoint=lambda:write_project(path,state),answer_selected=Mock())
            with patch('core.image_store._write_once',side_effect=AssertionError('asset write')):
                commit_metadata(app,updates)
            reloaded=load_project(path)
            self.assertEqual(reloaded['questions'][0].pop('curriculum_tags'),TAGS)
            self.assertEqual(reloaded['questions'][0].pop('knowledge_atoms')[0]['atom_key'],'word:bridge')
            self.assertEqual(reloaded,before)
            self.assertEqual({f.name:(f.stat().st_mtime_ns,f.read_bytes()) for f in asset_directory(path).iterdir()},asset_stats)

    def test_legacy_backfill_waits_for_normal_save(self):
        with TemporaryDirectory() as directory:
            path=Path(directory)/'legacy.gradedesk.json'
            data=project_fixture();data['version']=1
            write_json_atomic(path,data)
            app=SimpleNamespace(project=load_project(path),checkpoint=Mock(),answer_selected=Mock())
            commit_metadata(app,{'q1':{'curriculum_tags':TAGS,'knowledge_atoms':[WORD]}})
            app.checkpoint.assert_not_called()
            self.assertEqual(load_project(path)['version'],1)
            self.assertEqual(app.project['questions'][0]['curriculum_tags'],TAGS)
            self.assertFalse(asset_directory(path).exists())

    def test_spelling_all_categories(self):
        for expected,actual,error in (
            ('bridge','','空白未写'),('crossed','cross','词形变化漏写/误写'),
            ('studies','study','词形变化漏写/误写'),('stopped','stoping','词形变化漏写/误写'),
            ('bridge','birdge','相邻字母倒置'),('bridge','brdge','漏写字母'),
            ('bridge','briidge','多写字母'),('bridge','bredge','元音混淆'),
            ('bridge','bricks','其他拼写错误'),('bridge','BRIDGE','')):
            with self.subTest(expected=expected,actual=actual):
                self.assertEqual(analyze_spelling_error(expected,actual),error)

    def test_choice_trap_and_fallback(self):
        q={**question(curriculum_tags=TAGS,knowledge_atoms=[GRAMMAR]),'type':'选择','answer':'B'}
        wrong=dict(verdict='incorrect',expected='B',error_tag='语法',transcription='(a)')
        self.assertEqual(atom_evidence(q,wrong)[0]['error_subtype'],'误用动词原形')
        self.assertEqual(atom_evidence(q,{**wrong,'transcription':'C'})[0]['error_subtype'],'误选C（正解B）')


class ArchiveAndPracticeTests(unittest.TestCase):
    def setUp(self):
        folder=TemporaryDirectory();self.addCleanup(folder.cleanup);self.root=Path(folder.name)
        self.register=ClassRegister(self.root/'classrooms.sqlite3')
        cid=self.register.save_name('测试班')
        classroom=self.register.list()[0]
        self.register.replace_students(classroom,[dict(id='s1',name='仅本地姓名',number='01')])
        self.classroom=self.register.list()[0]
        self.cid=cid

    def archive(self,day,correct=False,atoms=(WORD,GRAMMAR)):
        project=project_fixture()
        project['project_id']='p'+day
        project['questions'][0].update(curriculum_tags=TAGS,knowledge_atoms=list(atoms))
        project['runs'][0]['results']=[result(correct)]
        assignment,rows,_=assignment_snapshot(project,{'id':'b1'},self.classroom,'作业',day)
        self.register.archive_batch(assignment,'b1',rows)
        return assignment,rows

    def test_archive_idempotent_and_deleted_evidence_disappears(self):
        assignment,rows=self.archive('2026-10-01')
        expected=self.register.atom_records(self.cid)
        self.assertEqual(len(expected),2)
        self.assertEqual(len(self.register.learning_records(self.cid)),1)
        self.register.archive_batch(assignment,'b1',rows)
        self.assertEqual(self.register.atom_records(self.cid),expected)
        self.register.archive_batch(assignment,'b1',[])
        self.assertEqual(self.register.atom_records(self.cid),[])
        self.assertEqual(self.register.learning_records(self.cid),[])

    def test_recency_mastery_and_no_duplicate_question_weight(self):
        self.archive('2026-10-01');self.archive('2026-10-02');self.archive('2026-10-03',True)
        rows=self.register.atom_records(self.cid,'s1')
        metric=weighted_mastery(rows,'skill_domain')['词汇运用']
        self.assertEqual(metric['count'],3)
        self.assertAlmostEqual(metric['rate'],1/(1+.75+.75**2))
        self.assertEqual(metric['status'],'核心薄弱项')
        self.assertEqual(atom_mastery(rows)[0]['mastery_status'],'weak')
        duplicate={**rows[-1],'question_id':'other-question'}
        self.assertTrue(all(r['mastery_status']=='weak' for r in atom_mastery([*rows,duplicate])))
        self.archive('2026-10-04',True)
        self.assertTrue(all(r['mastery_status']=='mastered' for r in atom_mastery(self.register.atom_records(self.cid))))
        self.archive('2026-10-05')
        self.assertTrue(all(r['mastery_status']=='weak' for r in atom_mastery(self.register.atom_records(self.cid))))

    def test_two_bad_assignments_are_core_even_with_two_attempts(self):
        self.archive('2026-10-01');self.archive('2026-10-02')
        self.assertEqual(weighted_mastery(self.register.atom_records(self.cid),'sub_skill')['单词拼写']['status'],'核心薄弱项')

    def test_dictation_pdf_and_retest_preserve_keys_without_printing_answer(self):
        self.archive('2026-10-01')
        rows=self.register.atom_records(self.cid);items=dictation_items(atom_mastery(rows),15)
        self.assertEqual(items[0]['prompt'],'桥')
        target=self.root/'practice.pdf'
        write_practice_pdf(target,items,(195,270),'回炉默写单')
        with fitz.open(target) as doc:
            self.assertEqual(len(doc),1)
            self.assertIn('桥',doc[0].get_text())
            self.assertIn('姓名',doc[0].get_text())
            self.assertIn('学号',doc[0].get_text())
            self.assertNotIn('bridge',doc[0].get_text())
        project_path=self.root/'practice.gradedesk.json'
        write_practice_project(project_path,items,(195,270),'回炉默写单')
        project=load_project(project_path)
        self.assertTrue(image_bytes(project['blank'][0]))
        self.assertIn('header_box',project['blank'][0])
        self.assertEqual(project['questions'][0]['knowledge_atoms'][0]['atom_key'],'word:bridge')
        self.assertEqual(project['questions'][0]['answer'],'bridge')
        self.assertTrue(project['questions'][0]['confirmed'])

    def test_anonymous_ai_request_validation_and_profile_html(self):
        self.archive('2026-10-01')
        rows=self.register.atom_records(self.cid);masteries=atom_mastery(rows)
        targets=practice_targets(masteries)
        prompt=practice_prompt(targets,5)
        self.assertIn('grammar:past_simple_irregular',prompt)
        self.assertNotIn('仅本地姓名',prompt)
        self.assertNotIn('student_id',prompt)
        key=targets[0]['atom_key']
        mock=dict(items=[dict(atom_key=key,prompt=f'Yesterday, I ___ (go) home at {i}.',answer='went',
                              explanation='用不规则动词过去式。',type='语法填空') for i in range(5)])
        with patch('core.engine.call_model',return_value=(json.dumps(mock),{})) as call:
            out=generate_practice({},targets,5,lambda _:None)
        self.assertEqual(len(out),5)
        self.assertEqual(call.call_args.args[2],[])
        self.assertEqual(out[0]['knowledge_atoms'][0]['atom_key'],key)
        retest=self.root/'variants.gradedesk.json'
        write_practice_project(retest,out,(210,297),'变式')
        self.assertTrue(all(not q['confirmed'] for q in load_project(retest)['questions']))
        export=self.root/'profile.html'
        write_profile_html(export,'<老师示例>',rows,masteries)
        text=export.read_text(encoding='utf-8')
        self.assertIn('&lt;老师示例&gt;',text)
        self.assertIn('未攻克错词',text)
