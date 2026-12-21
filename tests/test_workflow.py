import unittest,copy
import cv2,numpy as np
from core.geometry import encode,register,map_point,check_box
from core.batching import append_scan_pages,edit_pairing_page,pair_pages,pairing_columns,reanchor,print_plan,offset_for
from core.pipeline import grade_template
from unittest.mock import patch
import json
class BatchTests(unittest.TestCase):
 def test_pairing(self):
  fs=[{'name':str(i)} for i in range(3)];bs=[{'name':'b'+str(i)} for i in range(3)]
  self.assertEqual(pair_pages(fs,bs,True)[0]['pages'][1]['name'],'b2')
  with self.assertRaises(ValueError):pair_pages(fs,bs[:2])
 def test_interrupted_back_scan_reserves_space_for_remaining_pages(self):
  from core.viewer import scanned_sheets
  fronts=['f1','f2','f3'];backs=['b3']
  self.assertEqual(pairing_columns(fronts,backs,True)[1],[None,None,'b3'])
  self.assertEqual(pairing_columns(fronts,backs,False)[1],['b3',None,None])
  self.assertEqual(scanned_sheets(fronts,backs,True)[-1],('003',[('正面','f3'),('背面','b3')]))
  append_scan_pages(backs,['b2','b1'])
  self.assertEqual([s['pages'] for s in pair_pages(fronts,backs,True)],[['f1','b1'],['f2','b2'],['f3','b3']])
 def test_drag_and_remove_only_change_selected_side(self):
  pending=dict(fronts=['f1','f2','f3'],backs=['b3','b1','b2'],reverse=True)
  edit_pairing_page(pending,'backs',0,target=1)
  self.assertEqual(pairing_columns(pending['fronts'],pending['backs'],True)[1],['b1','b2','b3'])
  edit_pairing_page(pending,'backs',1)
  self.assertEqual(pairing_columns(pending['fronts'],pending['backs'],True)[1],['b1',None,'b3'])
  with self.assertRaises(ValueError):pair_pages(pending['fronts'],pending['backs'],True)
  append_scan_pages(pending['backs'],['replacement'])
  edit_pairing_page(pending,'fronts',0,target=2)
  self.assertEqual([s['pages'] for s in pair_pages(pending['fronts'],pending['backs'],True)],
                   [['f3','b1'],['f2','replacement'],['f1','b3']])
  edit_pairing_page(pending,'backs',1)
  edit_pairing_page(pending,'backs',2,target=1)
  self.assertEqual(pairing_columns(pending['fronts'],pending['backs'],True)[1],['b1','b3',None])
 def test_registration(self):
  a=np.full((1080,780,3),255,np.uint8)
  for i in range(15):
   cv2.putText(a,f'{i+1}. Choose answer: cat dog bird {i*17}',(60,80+i*60),cv2.FONT_HERSHEY_SIMPLEX,.6,(0,0,0),1)
  M=cv2.getRotationMatrix2D((390,540),1,1);M[:,2]+=[5,-3]
  b=cv2.warpAffine(a,M,(780,1080),borderValue=(255,255,255));_,reg=register(encode(a),encode(b))
  pt=map_point([.3,.6],reg);expected=M@np.array([.3*780,.6*1080,1])
  self.assertLess(np.linalg.norm(np.array(pt)*[780,1080]-expected),1)
  with self.assertRaises(ValueError):register(encode(a),encode(np.full_like(a,255)))
 def test_marks(self):
  reg={'matrix':[[1,0,10],[0,1,20]],'template_size':[780,1080],'scan_size':[780,1080]}
  q={'id':'x','write_box':[.2,.2,.7,.4],'anchor':[.3,.3],'number_bbox':[.1,.2,.12,.22]}
  r={'id':'x','page':1,'verdict':'correct','is_blank':False}
  reanchor([r],[q],{'1':reg},[195,270]);b=r['mark_box']
  self.assertAlmostEqual((b[2]-b[0])*195,8);self.assertAlmostEqual((b[3]-b[1])*270,5.76)
  r.update(verdict='incorrect',answer_bbox=[.2,.22,.6,.28]);reanchor([r],[q],{'1':reg},[195,270]);self.assertGreater(r['mark_box'][2]-r['mark_box'][0],.4)
  r['answer_bbox']=[.8,.8,.9,.9];reanchor([r],[q],{'1':reg},[195,270]);self.assertTrue(r['position_pending'])
 def test_gate_and_offsets(self):
  r={'page':1,'reviewed':True,'position_pending':False,'verdict':'correct'}
  p={'revision':1,'submissions':[{'name':'001','batch_id':'b','mapping':[1],'pages':[{}]}],'runs':[{'submission':0,'revision':1,'results':[r],'registrations':{'1':{'accepted':True}}}], 'settings':{'printer_offset':[1,2],'batch_offsets':{'b':{'1':[3,4]}}}}
  p['runs'][0]['coordinate_space']='template';p['calibrations']={'b':{'1':{'revision':1,'paper':[195,270],'offset':[4,6]}}}
  self.assertEqual(offset_for(p,'b',1),[4,6]);self.assertEqual(len(print_plan(p,'b',1)),1)
  r['reviewed']=False
  self.assertEqual(len(print_plan(p,'b',1)),1)
  r['geometry_review']=True
  with self.assertRaises(ValueError):print_plan(p,'b',1)
 def test_crop_pipeline(self):
  page=encode(np.full((1080,780,3),255,np.uint8));reg={'matrix':[[1,0,0],[0,1,0]],'template_size':[780,1080],'scan_size':[780,1080]}
  q={'id':'x','label':'1','page':1,'type':'fill','prompt':'cat','answer':'cat','rubric':'meaning','write_box':[.2,.2,.5,.3],'anchor':[.3,.25],'number_bbox':[.1,.2,.12,.22]}
  replies=[({'items':[{'id':'x','transcription':'cat','uncertain':False,'is_blank':False,'answer_bbox':[.2,.2,.8,.8]}]},{}),({'items':[{'id':'x','verdict':'correct','reason':'ok'}]}, {})]
  with patch('core.pdf_reference.register_clean',return_value=(page,reg)),patch('core.engine.call_model',side_effect=[(json.dumps(a),b) for a,b in replies]):
   out=grade_template({},[q],[page],{'pages':[page],'mapping':[1]},[195,270],lambda x:None)
  self.assertEqual(out['results'][0]['verdict'],'correct');self.assertFalse(out['results'][0]['position_pending'])
if __name__=='__main__':unittest.main()
