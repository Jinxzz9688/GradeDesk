import unittest
from unittest.mock import patch
import numpy as np
from core.long_work import context_pages, parse_mapping, split_books
from core.geometry import encode
from core.auto_review import grade_with_review
from core.omr import rect


class BookTests(unittest.TestCase):
    def test_whole_books(self):
        m=parse_mapping('1-16',16)
        b,subs=split_books([('a',list(range(32))),('b',list(range(16)))],m,16,'test')
        self.assertEqual(b['count'],3)
        self.assertEqual(subs[1]['pages'][12],28)
        self.assertEqual(subs[0]['mapping'][-1],16)
        self.assertEqual(subs[2]['batch_id'],b['id'])
        with self.assertRaises(ValueError):
            split_books([('a',list(range(15))),('b',list(range(17)))],m,16,'test')

    def test_mapping(self):
        self.assertEqual(parse_mapping('1-3，5,13',16),[1,2,3,5,13])
        for s in ['1-4,3','1-17','0','5-2','']:
            with self.assertRaises(ValueError):parse_mapping(s,16)

    def test_neighbours(self):
        for n in [1,2,8,13,32]:
            for refs in [0,2,9,32]:
                for target in range(1,n+1):
                    parts=context_pages(list(range(1,n+refs+1)),n,target)
                    self.assertLessEqual(len(parts),8)
                    self.assertIn(target,parts)
                    if target<n:self.assertIn(target+1,parts)
                    if target>1:self.assertIn(target-1,parts)

    def test_generate(self):
        from core.answers import generate_answers
        pages=[dict(tag=f'空白卷第{i}页') for i in range(1,17)]
        seen=[]
        def model(c,prompt,imgs):
            n=len(seen)+1
            self.assertIn(pages[n-1],imgs)
            self.assertLessEqual(len(imgs),8)
            seen.append(n)
            return dict(questions=[dict(id='q',page=n,type='选择题',label='1',group='g',prompt='test',answer='B',rubric='B',needs_context=False)]),{}
        with patch('core.engine.call_model',model),patch('core.engine.parse_json',lambda x,r:x):
            result=generate_answers({},'',pages,16,lambda r:None)
        self.assertEqual([q['page'] for q in result['questions']],list(range(1,17)))

    def test_grade_16(self):
        a=np.full((640,640,3),255,dtype=np.uint8)
        template=encode(a)
        a[256:282,128:160]=0
        student=encode(a)
        nums=list(range(1,17))
        boxes=[[.1,.4,.15,.44],[.2,.4,.25,.44]]
        qs=[dict(id=str(n),page=n,label='1',type='单选题',answer='B',confirmed=True,
                 layout_source='manual',omr_boxes=boxes,write_box=rect(boxes)) for n in nums]
        sub=split_books([('pdf',[student]*16)],nums,16,'test')[1][0]
        run=grade_with_review({'_grading_mode':'fast','_parallel_grade_groups':True},qs,[template]*16,sub,[210,297],
              lambda _:None,prepared={i:(student,dict(alignment_checked=True)) for i in nums})
        self.assertEqual([r['page'] for r in run['results']],nums)
        self.assertTrue(all(r['verdict']=='correct' for r in run['results']))
        self.assertIn('16',run['review_pages'])
