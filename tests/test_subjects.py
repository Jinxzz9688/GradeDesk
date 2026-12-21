import unittest
from core.subjects import validate,preset,hint,apply_rules,load,list_packs,title
import json
from tempfile import TemporaryDirectory
from pathlib import Path

class SubjectTests(unittest.TestCase):
    def test_old(self):
        self.assertEqual(hint({}),'')
        self.assertEqual(hint({'subject_pack':preset('英语','')}),'')
    def test_grade(self):
        q={'answer':'0.5','rubric':'只看结果'}
        pack={'subject_pack':preset('数学','允许等价分数')}
        out=apply_rules(pack,[q])[0]
        self.assertIn('允许等价分数',out['rubric'])
        self.assertEqual(q['rubric'],'只看结果')
        self.assertEqual(out['answer'],'0.5')
    def test_import(self):
        with TemporaryDirectory() as tmp:
            f=Path(tmp)/'test.gradedesk-subject.json'
            a=preset('语文','按要点')
            f.write_text(json.dumps(a),'utf8')
            self.assertEqual(load(f),a)
            f.write_bytes(b' '*16385)
            with self.assertRaises(ValueError):load(f)
    def test_invalid(self):
        for extra in (dict(code='a'),dict(schema=True),dict(version='../a'),dict(rule='x'*1201)):
            with self.assertRaises(ValueError):validate(dict(preset('英语',''),**extra))

    def test_primary_chinese_pack_and_session_options(self):
        packs = list_packs()
        titles = [title(p) for p in packs]
        self.assertIn('小学语文 v1.0', titles)
        self.assertIn('语文阅读 v1.0', titles)
        chinese = next(p for p in packs if p['name'] == '小学语文')
        self.assertIn('忠实转录', chinese['rule'])
        self.assertIn('错别字', chinese['rule'])

        from server.session import WorkspaceSession
        from server import workflow_ops as wf
        with TemporaryDirectory() as tmp:
            sess = WorkspaceSession(data_dir=Path(tmp) / 'data')
            setup = wf.get_setup_state(sess)
            self.assertEqual(setup['subject_pack']['name'], '小学语文')
            wf.update_setup_options(sess, subject_key='__none__')
            self.assertIsNone(wf.get_setup_state(sess)['subject_pack'])
            custom_file = Path(tmp) / 'custom.gradedesk-subject.json'
            custom_file.write_text(json.dumps(preset('四上默写专项', '严抓笔画与声调'), ensure_ascii=False), 'utf-8')
            imported = wf.import_subject_pack(sess, str(custom_file))
            self.assertEqual(imported['imported']['name'], '四上默写专项')
            self.assertEqual(sess.project['subject_pack']['name'], '四上默写专项')

    def test_gemini_openai_catalog_and_tier(self):
        from core.model_registry import CATALOG_BY_ID, default_hub_config, resolve_hub_stages
        self.assertIn('gemini_openai', CATALOG_BY_ID)
        model_ids = [m['id'] for m in CATALOG_BY_ID['gemini_openai']['models']]
        self.assertIn('gemini-3.8-flash', model_ids)
        self.assertIn('gemini-4-neon', model_ids)
        hub = default_hub_config()
        hub['enabled'] = True
        hub['active_vendor'] = 'gemini_openai'
        resolved = resolve_hub_stages(hub, {'timeout_seconds': 60})
        self.assertEqual(resolved['primary']['model'], 'gemini-3.8-flash')
        self.assertEqual(resolved['analyze']['model'], 'gemini-3.8-flash')
