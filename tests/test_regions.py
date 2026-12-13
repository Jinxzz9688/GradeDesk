import copy,unittest
import cv2,numpy as np
from core.regions import read_box,table_proposal
from core.geometry import encode

class RegionTests(unittest.TestCase):
 def test_overlap_padding_does_not_move_neighbor(self):
  a={'write_box':[.2,.2,.5,.24],'read_padding':[.04,.03]}
  b={'write_box':[.2,.24,.5,.28]};saved=copy.deepcopy(b)
  self.assertGreater(read_box(a)[3],read_box(b)[1]);self.assertEqual(b,saved)
 def test_paper_edges_clip_read_window_only(self):
  q={'write_box':[.01,.01,.99,.99],'read_padding':[.1,.1]}
  self.assertEqual(read_box(q),[0,0,1,1]);self.assertEqual(q['write_box'],[.01,.01,.99,.99])
 def test_table_drift_fixed_without_mutating_source(self):
  a=np.full((1500,1100,3),255,np.uint8)
  for y in [300,350,400,450,500]:cv2.line(a,(100,y),(1000,y),(100,100,100),2)
  qs=[{'id':f'P1-Q1-{i+1}','page':1,'write_box':[.2 if i%2==0 else .6,.2+(i//2)*.045,.45 if i%2==0 else .85,.24+(i//2)*.045]} for i in range(8)]
  saved=copy.deepcopy(qs);out,n=table_proposal(qs,qs[0],encode(a))
  self.assertEqual(n,8);self.assertEqual(qs,saved)
  self.assertAlmostEqual(out[-1]['write_box'][1],450/1500-.003,delta=.003)
  self.assertGreater(out[0]['write_box'][3],out[2]['write_box'][1])
 def test_no_rules_preserves_source(self):
  qs=[{'id':f'P1-Q1-{i+1}','page':1,'write_box':[.2,.2+(i//2)*.04,.5,.24+(i//2)*.04]} for i in range(8)]
  saved=copy.deepcopy(qs)
  with self.assertRaises(ValueError):table_proposal(qs,qs[0],encode(np.full((1500,1100,3),255,np.uint8)))
  self.assertEqual(qs,saved)
