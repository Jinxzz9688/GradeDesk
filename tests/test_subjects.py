import unittest
from core.subjects import validate,preset,hint,apply_rules,load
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
