import unittest,copy
import fitz,numpy as np
from core.pdf_reference import extract_fields,apply_native_pages,map_pdf_box,expand_native_read_regions
from core.regions import read_box
class NativePDFTests(unittest.TestCase):
 def test_extract_actual_underline_not_equal_row_spacing(self):
  doc=fitz.open();p=doc.new_page()
  p.insert_text((60,150),'1. Oil');p.insert_text((140,150),'________________')
  p.insert_text((60,195),'2. Art');p.insert_text((60,230),'________________')
  fields=extract_fields(p)
  self.assertEqual(len(fields),2);self.assertEqual(fields[1]['prompt'],'Art')
  self.assertGreater(fields[1]['lines'][0][1]-fields[0]['lines'][0][1],70)
 def test_ambiguous_prompts_not_overwritten(self):
  q={'id':'P1-Q1-1','page':1,'prompt':'oil','write_box':[.1,.1,.2,.2],'answer':'oil'}
  f={'prompt':'oil','number_bbox':[5,10,10,20],'lines':[[20,10,90,20]]}
  out=apply_native_pages([q],[{'native_fields':[f,f],'native_size':[100,100]}])
  self.assertEqual(out,[q])
 def test_native_coordinates_preserve_answer_and_overflow(self):
  q={'id':'P1-Q1-1','page':1,'prompt':'Art','write_box':[.1,.1,.2,.2],'answer':'correct','confirmed':True};saved=copy.deepcopy(q)
  out=apply_native_pages([q],[{'native_fields':[{'prompt':'Art','number_bbox':[5,10,10,20],'lines':[[20,30,60,40]]}],'native_size':[100,100]}])[0]
  self.assertEqual(q,saved);self.assertTrue(out['confirmed']);self.assertEqual(out['answer'],'correct');self.assertAlmostEqual(out['write_box'][1],.297)
  self.assertGreater(read_box(out)[2],.99)
 def test_pdf_to_existing_template_affine(self):
  b=map_pdf_box([10,20,30,40],(100,100),np.float64([[2,0,10],[0,3,20]]),(100,100),(400,500))
  np.testing.assert_allclose(b,[.075,.16,.175,.28])
