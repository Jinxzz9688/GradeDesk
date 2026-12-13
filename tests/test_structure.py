import unittest
from core.structured_layout import merged_rows,repair_page_numbers,locate
from unittest.mock import patch
class StructureTests(unittest.TestCase):
 def test_split_sentence_joins(self):
  rows=[{'text':'1. My sister is','score':.99,'box':[.1,.2,.3,.22]},{'text':'(tall) than me.','score':.99,'box':[.5,.2,.7,.22]}]
  q={'id':'q','page':1,'prompt':'My sister is ___ (tall) than me.'}
  with patch('core.structured_layout.verticals',return_value=[]):out=locate([q],{},rows,[[.31,.223,.49]])[0]
  self.assertEqual(out['layout_source'],'local_structure_v086');self.assertAlmostEqual(out['write_box'][0],.31)
 def test_wrong_page_repaired_only_unique(self):
  q={'id':'q','page':2,'prompt':'My brother is thirteen. → __'}
  repair_page_numbers([q],[[{'text':'4. My brother is thirteen.'}],[]]);self.assertEqual(q['page'],1)
 def test_brackets_do_not_claim_underline_success(self):
  q={'id':'q','page':1,'prompt':'Birds can fly.'};rows=[{'text':'1. ( ) Birds can fly.','score':.99,'box':[.1,.2,.8,.23]}]
  with patch('core.structured_layout.verticals',return_value=[]):out=locate([q],{},rows,[])[0]
  self.assertEqual(out['layout_source'],'ocr_prompt_only');self.assertTrue(out['auto_layout_note'])
