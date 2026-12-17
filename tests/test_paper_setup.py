import unittest,tempfile
from unittest.mock import patch
from pathlib import Path
import fitz,numpy as np,cv2
from core.paper_setup import make_sheet,measure,select_sheets,combine,profile
from core.print_calibration import command_point

class TestPaper(unittest.TestCase):
 def test_roundtrip(self):
  with tempfile.TemporaryDirectory() as folder,patch('core.paper_setup.default_print_dir',return_value=Path(folder)):
   size=[195,270]
   with fitz.open(make_sheet(size)) as doc:
    pix=doc[0].get_pixmap(dpi=254)
    arr=np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width,3)
    moved=cv2.warpAffine(arr,np.float32([[1,0,0],[0,1.005,8.25]]),(pix.width,pix.height),borderValue=(255,255,255))
    vals=measure(moved,size)
    self.assertTrue(np.allclose(vals,[0,1,0,2],atol=.18),vals)
    for y in (35,135,235):
     sent=command_point(80,y,size,vals)[1]
     self.assertAlmostEqual(sent*1.005+.825,y,delta=.18)
    with self.assertRaises(ValueError):measure(moved[::-1,::-1],size)
    profile({},1,size,vals)
    self.assertEqual(profile({},1,size),vals)
    self.assertIsNone(profile({},2,size))
    self.assertIsNone(profile({'printer_name':'other'},1,size))
 def test_custom_sizes(self):
  with tempfile.TemporaryDirectory() as folder,patch('core.paper_setup.default_print_dir',return_value=Path(folder)):
   for size in ([70,70],[270,195],[210,297],[92.35,78.25],[600,600]):
    with self.subTest(size=size),fitz.open(make_sheet(size)) as doc:
     pix=doc[0].get_pixmap(dpi=127)
     arr=np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width,3)
     vals=measure(arr,size)
     self.assertTrue(np.allclose(vals,0,atol=.3),vals)
     self.assertTrue(np.allclose(command_point(20,30,size,vals),[20,30],atol=.4))
 def test_ranges(self):
  p=[dict(sheet_no=n) for n in [5,4,3,1]]
  self.assertEqual(select_sheets(p,'1,3-4'),p[1:])
  self.assertEqual(select_sheets(p,'001'),p[-1:])
  for bad in ('1-3','0','7','5-4','1,'):
   with self.assertRaises(ValueError):select_sheets(p,bad)
 def test_duplex(self):
  with tempfile.TemporaryDirectory() as folder,patch('core.paper_setup.print_artifact') as render:
   folder=Path(folder)
   def create(rows,side,*args):
    path=folder/f'{side}.pdf'
    with fitz.open() as doc:
     for r in rows:doc.new_page(width=195*72/25.4,height=270*72/25.4).insert_text((20,20),str(r['submission'])+str(side))
     doc.save(path)
    return (path,rows,''),False
   render.side_effect=create
   p=[dict(submission=n,sheet_no=n) for n in [3,1]]
   (path,_,_),_=combine(p,p[::-1],[195,270],[None]*2,[None]*2,folder,'duplexlong')
   with fitz.open(path) as doc:self.assertEqual([pg.get_text().strip() for pg in doc],['31','32','11','12'])

 def test_width_gradient(self):
  with tempfile.TemporaryDirectory() as folder,patch('core.paper_setup.default_print_dir',return_value=Path(folder)):
   size=[195,270]
   with fitz.open(make_sheet(size)) as doc:
    pix=doc[0].get_pixmap(dpi=254)
    arr=np.frombuffer(pix.samples,np.uint8).reshape(pix.height,pix.width,3)
    moved=cv2.warpAffine(arr,np.float32([[1.0086,0,2],[0,1.006,10]]),(pix.width,pix.height),borderValue=(255,255,255))
    vals=measure(moved,size)
    self.assertEqual(len(vals),6)
    profile({},1,size,vals)
    for x in (22,97,173):
     for y in (35,235):
      a,b=command_point(x,y,size,profile({},1,size))
      self.assertAlmostEqual(a*1.0086+.2,x,delta=.18)
      self.assertAlmostEqual(b*1.006+1,y,delta=.18)

 def test_stale_scanner(self):
  from core.hanvon_webscan import _device
  from unittest.mock import Mock
  ws=Mock()
  ws.recv.return_value='@|@请等待汉王扫描仪完成上次扫描!'
  with self.assertRaisesRegex(ValueError,'上次扫描'):_device(ws)
  self.assertEqual(ws.send.call_count,1)

class SharedCalibration(unittest.TestCase):
 def test_shared_and_override(self):
  from core.print_calibration import saved_calibration
  with tempfile.TemporaryDirectory() as folder,patch('core.paper_setup.default_print_dir',return_value=Path(folder)):
   s=dict(printer_name='p',scanner_profile='s')
   paper=[195,270]
   a=[1,1,1,2,.008,.0002]
   profile(s,1,paper,a)
   self.assertEqual(saved_calibration(s,2,paper),a)
   for other in (dict(s,printer_name='p2'),dict(s,scanner_profile='other')):
    self.assertIsNone(saved_calibration(other,2,paper))
   self.assertIsNone(saved_calibration(s,2,[210,297]))
   b=[0,0,0,0]
   profile(s,2,paper,b)
   self.assertEqual(saved_calibration(s,2,paper),b)
   profile(s,2,paper,None)
   self.assertEqual(saved_calibration(s,2,paper),a)
   profile(s,1,paper,None)
   profile(s,2,paper,b)
   self.assertEqual(saved_calibration(s,1,paper),b)
   s['print_geometry']={'1':dict(paper=paper,printer='p',shifts=a[:4])}
   self.assertEqual(saved_calibration(s,1,paper),a[:4])
   self.assertEqual(saved_calibration(s,2,paper),b)
