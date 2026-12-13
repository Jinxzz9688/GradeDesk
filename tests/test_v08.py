import unittest,copy,json
from unittest.mock import patch
import numpy as np
from core.geometry import encode
from core.pipeline import grade_template
from core.layout import place_mark,relative_box,approve_clear,calibration_valid,seed_layout
from core.batching import print_plan,latest_runs

class V08Tests(unittest.TestCase):
 def setUp(self):
  self.page=encode(np.full((1080,780,3),255,np.uint8))
  self.q={'id':'q','label':'1','page':1,'type':'填空','prompt':'Spell cat','answer':'cat','rubric':'正确拼写','write_box':[.2,.2,.6,.4],'number_bbox':[.1,.2,.12,.22]}
 def invoke(self,read,registered=False):
  reg={'matrix':[[1,0,20],[0,1,12]],'template_size':[780,1080],'scan_size':[780,1080]}
  answers=[(json.dumps({'items':[read]}),{}),(json.dumps({'items':[{'id':'q','verdict':'correct','reason':'correct'}]}),{})]
  progress=[]
  with patch('core.pdf_reference.register_clean',side_effect=ValueError('try standard')), patch('core.geometry.register',**({'return_value':(self.page,reg)} if registered else {'side_effect':ValueError('小幅偏移，质量不足')})),patch('core.engine.call_model',side_effect=answers) as call:
   result=grade_template({},[self.q],[self.page],{'pages':[self.page],'mapping':[1]},[195,270],lambda x:None,progress.append)
  return result,progress,call
 def test_bad_registration_does_not_submit(self):
  with self.assertRaisesRegex(ValueError,'整份未发送'):
   self.invoke({'id':'q'},False)
 def test_scan_translation_not_added_to_print_coordinates(self):
  t={'id':'q','transcription':'cat','uncertain':False,'is_blank':False,'answer_bbox':[.25,.25,.5,.5]}
  out,_,_=self.invoke(t,True);r=out['results'][0]
  # Crop is [0.17,0.175,0.63,0.425] rounded to pixels. No +20/780 scanner shift.
  expected=(int(.17*780)/780)+.375*(int(.63*780)/780-int(.17*780)/780)
  self.assertAlmostEqual((r['mark_box'][0]+r['mark_box'][2])/2,expected)
 def test_each_writer_has_own_check(self):
  boxes=[]
  for b in [[.2,.22,.25,.25],[.4,.3,.5,.33]]:
   r={'id':'q','verdict':'correct','answer_bbox':b};place_mark(r,self.q,[195,270]);boxes.append(r['mark_box'])
   self.assertAlmostEqual((r['mark_box'][2]-r['mark_box'][0])*195/((r['mark_box'][3]-r['mark_box'][1])*270),1/.72)
  self.assertNotEqual(boxes[0],boxes[1])
 def test_uncertain_fallback_does_not_fake_position(self):
  t={'id':'q','transcription':'cat','uncertain':False,'is_blank':False,'answer_bbox':None}
  out,_,_=self.invoke(t,True);r=out['results'][0]
  self.assertEqual(r['verdict'],'correct');self.assertFalse(r['position_pending']);self.assertTrue(r['geometry_review'])
  self.assertEqual(r['candidate_source'],'printed_anchor')
 def test_layout_never_requires_manual_anchor(self):
  q={'bbox':[.2,.2,.4,.3]};seed_layout([q]);self.assertEqual(q['write_box'],q['bbox'])
  r={'id':'q','verdict':'incorrect','is_blank':True,'template_number_bbox':[.2,.2,.22,.22]};place_mark(r,{'number_bbox':None},[195,270]);self.assertFalse(r['position_pending'])
 def project(self):
  row={'id':'q','page':1,'verdict':'correct','reviewed':False,'position_pending':False,'geometry_review':False}
  return {'revision':2,'settings':{'paper':[195,270],'printer_offset':[0,0]},'submissions':[{'batch_id':'b','name':f'{i:03d}','mapping':[1],'pages':[{}]} for i in range(3)],'runs':[{'submission':i,'revision':2,'coordinate_space':'template','results':[copy.deepcopy(row)]} for i in range(2)],'calibrations':{'b':{'1':{'revision':2,'paper':[195,270],'offset':[0,0]}}}}
 def test_one_calibration_approves_clear_only(self):
  p=self.project();p['runs'][1]['results'][0]['geometry_review']=True
  self.assertEqual(approve_clear(p,'b'),1);self.assertTrue(p['runs'][0]['results'][0]['reviewed']);self.assertFalse(p['runs'][1]['results'][0]['reviewed'])
  p['settings']['printer_offset']=[1,0];self.assertFalse(calibration_valid(p,'b',1))
 def test_exclusion_preserves_indices_and_unblocks_output(self):
  p=self.project();approve_clear(p,'b')
  with self.assertRaises(ValueError):print_plan(p,'b',1)
  p['submissions'][2]['excluded']=True
  plan=print_plan(p,'b',1);self.assertEqual([x['submission'] for x in plan],[0,1]);self.assertEqual([x['student'] for x in plan],['000','001'])
  p['submissions'][0]['excluded']=True
  self.assertEqual(list(latest_runs(p,'b')),[1]);self.assertEqual(print_plan(p,'b',1)[0]['submission'],1)
 def test_invalid_relative_bounds(self):
  self.assertIsNone(relative_box([.7,.7,.8,.8],[.1,.1,.5,.5],[.2,.2,.6,.6]))
if __name__=='__main__':unittest.main()
