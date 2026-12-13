import unittest,copy
from unittest.mock import patch
from core.auto_layout import match_rows,auto_layout,ocr_rows
class AutoLayoutTests(unittest.TestCase):
 def test_measured_line_overrides_bad_model_box(self):
  q={'id':'a','page':1,'prompt':'cat','write_box':[.1,.8,.5,.9],'answer':'cat'};saved=copy.deepcopy(q)
  rows=[{'text':'1. cat','score':.99,'box':[.1,.2,.2,.22]}]
  out=match_rows([q],rows,[[.22,.225,.7]])[0]
  self.assertEqual(q,saved);self.assertEqual(out['layout_source'],'ocr_lines_v085');self.assertLess(out['write_box'][1],.23);self.assertEqual(out['answer'],'cat')
 def test_duplicate_text_requires_review(self):
  row={'text':'cat','score':.99,'box':[.1,.2,.2,.22]}
  out=match_rows([{'id':'a','prompt':'cat'}],[row,copy.deepcopy(row)],[[.22,.225,.7]])[0]
  self.assertIn('auto_layout_note',out);self.assertNotIn('write_box',out)
 def test_ocr_failure_returns_visible_note(self):
  qs=[{'id':'a','page':1,'prompt':'cat','write_box':[.1,.2,.3,.4]}]
  with patch('core.auto_layout.ocr_rows',side_effect=RuntimeError('missing model')):
   out,report=auto_layout(qs,[{}])
  self.assertIn('missing model',out[0]['auto_layout_note']);self.assertEqual(report[0]['local'],0)
 def test_native_pdf_does_not_start_ocr(self):
  q={'id':'a','page':1,'prompt':'cat'}
  page={'native_size':[100,100],'native_fields':[{'prompt':'cat','number_bbox':[5,5,10,10],'lines':[[20,10,80,20]]}]}
  with patch('core.auto_layout.ocr_rows') as ocr:
   out,report=auto_layout([q],[page])
  ocr.assert_not_called();self.assertEqual(report[0]['local'],1)
 def test_cache_reused_without_model(self):
  import hashlib
  page={'image':'dummy','local_ocr':{'sha256':hashlib.sha256(b'dummy').hexdigest(),'rows':[{'text':'cached'}]}}
  self.assertEqual(ocr_rows(page),[{'text':'cached'}])
