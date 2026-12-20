import unittest,fitz
from core.scorecard import collect,render
from core.roster_matcher import switch_class

class Scores(unittest.TestCase):
    def setUp(self):
        self.room=dict(id='a',name='602',students=[dict(id=str(i),number=str(i),name='学生'+str(i)) for i in range(3)])
        self.batch=dict(id='b',classroom=dict(id='a',name='602'))
        self.d=dict(revision=1,questions=[dict(id='Q1-1')],submissions=[
           dict(id=str(i),batch_id='b',student_id=str(i),student_name='学生'+str(i)) for i in range(2)],
           runs=[dict(revision=1,submission=i,results=[dict(id='Q1-1',verdict=v)]) for i,v in enumerate(['incorrect','correct'])])
    def test_order_rate(self):
        rows,tail,rates=collect(self.d,self.batch,self.room)
        self.assertEqual((rows[0][1],tail,rates),(2,[('学生2','未提交')],[.5]))
        with fitz.open(stream=render(self.d,self.batch,self.room,[195,270]),filetype='pdf') as pdf:
            self.assertEqual(len(pdf),1)
            self.assertIn('50%',pdf[0].get_text())
    def test_unknown(self):
        self.d['submissions'][1].pop('student_id')
        self.assertEqual(collect(self.d,self.batch,self.room)[1],[('学生1','待确认'),('学生2','待确认')])
    def test_restore(self):
        self.batch['absent_student_ids']=['2']
        switch_class(self.d,self.batch,dict(id='c',name='601',students=[]))
        self.assertNotIn('student_id',self.d['submissions'][0])
        restored,rollback=switch_class(self.d,self.batch,self.room)
        self.assertTrue(restored)
        self.assertEqual(self.d['submissions'][0]['student_id'],'0')
        self.assertEqual(self.batch['absent_student_ids'],['2'])
        rollback()
        self.assertNotIn('student_id',self.d['submissions'][0])

    def test_title(self):
        self.batch['name']='英语周练'
        for name in [None,'期末作业']:
            with fitz.open(stream=render(self.d,self.batch,self.room,[195,270],name),filetype='pdf') as pdf:
                self.assertIn(name or '英语周练',pdf[0].get_text().replace(' ',''))
