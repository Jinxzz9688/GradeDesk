import unittest
from core.number_adjust import retained_face,changes,anchor

class NumberAdjust(unittest.TestCase):
 def test_keep_face(self):
  p={'submissions':[dict(mapping=m,batch_id='b') for m in ([1,2],[1,2],[1],[2,1])]}
  a,b,c,d=[dict(submission=i) for i in range(4)]
  self.assertEqual(retained_face(p,a,b,1),1)
  self.assertEqual(retained_face(p,a,c,1),0)
  self.assertEqual(retained_face(p,a,d,1),0)
  self.assertEqual(retained_face(p,None,b,1),0)
 def test_moves_only_eligible(self):
  rows=[dict(id='Q',page=1,verdict='incorrect',reviewed=True,**kw) for kw in ({},{'manual_mark':True},{'position_pending':True},{'is_blank':True})]
  runs=[dict(revision=1,submission=i,results=[row],coordinate_space='template') for i,row in enumerate(rows)]
  p=dict(runs=runs,revision=1,submissions=[dict(batch_id='b') for r in rows],questions=[dict(id='Q',page=1)])
  boxes={'Q':anchor(.35,.2,[195,270])}
  for obj,edit in changes(p,'b',boxes):obj.update(edit)
  self.assertEqual(['mark_box' in r for r in rows],[False,False,False,True])
  rows[0].update(is_blank=True,transcription='B')
  for obj,edit in changes(p,'b',boxes):obj.update(edit)
  self.assertEqual(['mark_box' in r for r in rows],[False,False,False,True])
  self.assertTrue(all(r['reviewed'] and r['verdict']=='incorrect' for r in rows))
  self.assertEqual(p['revision'],1)
