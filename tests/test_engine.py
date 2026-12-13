import unittest, copy, json
from unittest.mock import patch
import fitz
from core.engine import *
Q={'id':'P1-1','group':'demo','page':1,'label':'1','type':'填空','prompt':'Spell dog','answer':'dog','rubric':'准确拼写','needs_context':False,'bbox':[.1,.1,.9,.2],'mark_x':.94,'mark_y':.15,'confirmed':True}
class EngineTests(unittest.TestCase):
 def test_question_duplicate(self):
  with self.assertRaises(ValueError):validate_questions({'questions':[copy.deepcopy(Q),copy.deepcopy(Q)]},1)
 def test_bounds(self):
  q=copy.deepcopy(Q);q['bbox']=[.8,.1,.2,.3]
  validate_questions({'questions':[q]},1)
  self.assertIsNone(q['bbox']);self.assertIn('未定位',q['geometry_note'])
 def test_review_reason(self):
  q=copy.deepcopy(Q);q['needs_context']=True;q['context_note']='缺第2段';self.assertIn('缺第2段',answer_reason(q))
  q['answer']='';self.assertIn('答案为空',answer_reason(q))
 def test_missing_grade(self):
  self.assertEqual(validate_items({'items':[]},['P1-1'],True)[0]['verdict'],'needs_review')
 def test_uncertain_override_and_no_answer_leak(self):
  calls=[]
  def fake(c,prompt,pages):
   calls.append(prompt)
   if len(calls)==1:return json.dumps({'items':[{'id':'P1-1','transcription':'dag','uncertain':True,'teacher_marks':'','note':'blur'}]}),{}
   return json.dumps({'items':[{'id':'P1-1','verdict':'correct','reason':'test','suggested_answer':'dog'}]}),{}
  with patch('core.engine.call_model',fake):r=grade({},[Q],[])
  self.assertEqual(r[0]['verdict'],'needs_review');self.assertNotIn('"answer":',calls[0]);self.assertIn('"answer":',calls[1])
 def test_pdf_gate(self):
  with self.assertRaises(ValueError):overlay_pdf([{'reviewed':False}], [1],195,270)
 def test_pdf_red_only(self):
  r={'id':'P1-1','page':1,'verdict':'correct','reviewed':True,'mark_x':.9,'mark_y':.2,'answer_bbox':[.2,.2,.3,.25]}
  data=overlay_pdf([r],[1,2],195,270);d=fitz.open(stream=data,filetype='pdf')
  self.assertEqual(len(d),2);self.assertAlmostEqual(d[0].rect.width*25.4/72,195,places=3)
  self.assertEqual(d[0].get_images(),[]);self.assertEqual(d[0].get_text(),'');self.assertGreater(len(d[0].get_drawings()),1);self.assertEqual(len(d[1].get_drawings()),0)
 def test_bad_position(self):
  r={'id':'x','page':1,'verdict':'incorrect','reviewed':True,'mark_x':0,'mark_y':.2,'mark_box':[-.01,.1,.1,.2]}
  with self.assertRaises(ValueError):overlay_pdf([r],[1],195,270)
class GeometryTests(unittest.TestCase):
 def test_blank_circles_number(self):
  from core.marks import init_mark,padded
  r={'id':'x','verdict':'incorrect','is_blank':True,'answer_bbox':[.2,.3,.7,.4],'number_bbox':[.08,.3,.1,.33]}
  init_mark(r);self.assertEqual(r['mark_box'],padded(r['number_bbox']));self.assertEqual(r['mark_target'],'题号')
 def test_written_range_and_manual_preservation(self):
  from core.marks import init_mark,padded
  r={'id':'x','verdict':'incorrect','answer_bbox':[.2,.3,.7,.4]}
  init_mark(r);self.assertEqual(r['mark_box'],padded(r['answer_bbox']))
  r['mark_box']=[.1,.1,.2,.2];init_mark(r);self.assertEqual(r['mark_box'],[.1,.1,.2,.2])
 def test_correct_uses_answer_not_margin(self):
  from core.marks import init_mark
  r={'id':'x','verdict':'correct','mark_x':.94,'mark_y':.8,'answer_bbox':[.2,.3,.4,.4]}
  init_mark(r);self.assertAlmostEqual((r['mark_box'][0]+r['mark_box'][2])/2,.3)
  self.assertFalse(r['position_pending'])
 def test_missing_position_has_no_margin_fallback(self):
  from core.marks import init_mark
  r={'id':'x','verdict':'correct','mark_x':.94,'mark_y':.8}
  init_mark(r);self.assertTrue(r['position_pending']);self.assertEqual(r['verdict'],'correct')
 def test_style_stable(self):
  from core.marks import variant,STYLES,check_points
  self.assertEqual(variant('q1'),variant('q1'))
  for style in STYLES:self.assertGreater(len(check_points(style,[.1,.1,.2,.2])),30)
 def test_circle_pdf_preserves_geometry(self):
  r={'id':'x','page':1,'verdict':'incorrect','reviewed':True,'mark_box':[.2,.3,.4,.5]}
  d=fitz.open(stream=overlay_pdf([r],[1],195,270),filetype='pdf');b=d[0].get_drawings()[0]['rect']
  self.assertAlmostEqual(b.x0/d[0].rect.width,.2,places=5);self.assertAlmostEqual(b.y1/d[0].rect.height,.5,places=5)
if __name__=='__main__':unittest.main()
