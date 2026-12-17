import unittest,tempfile
from pathlib import Path
import fitz
import numpy as np
from core.geometry import encode
from core.digital import export

class Digital(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'out.pdf'
        self.project=dict(submissions=[],revision=2,runs=[])
        for i in range(3):
            pages=[encode(np.full((90,65,3),30*i+side,np.uint8)) for side in (1,2)]
            self.project['submissions'].append(dict(batch_id='b',mapping=[1,2],pages=pages,excluded=i==1))
            rows=[dict(id=str(s),page=s,mark_box=[.2,.2,.4,.4],verdict='correct') for s in (1,2)]
            self.project['runs'].append(dict(revision=2,coordinate_space='template',submission=i,
                review_pages=dict(zip(('1','2'),pages)),results=rows))
    def save(self,**opts):
        export(self.project,'b',[195,270],self.path,**opts)
    def test_original(self):
        del self.project['runs']
        for numbers,values in [('',[1,2,61,62]),('003',[61,62]),('3,1',[1,2,61,62])]:
            self.save(numbers=numbers,annotated=False)
            with fitz.open(self.path) as doc:
                self.assertEqual([fitz.Pixmap(doc,p.get_images()[0][0]).samples[0] for p in doc],values)
                self.assertTrue(all(not p.get_drawings() for p in doc))
        with self.assertRaises(ValueError):self.save(numbers='2',annotated=False)
    def test_marked(self):
        self.save()
        with fitz.open(self.path) as doc:self.assertEqual(len(doc),4)
        self.project['runs'][0]['results'][0]['verdict']='needs_review'
        self.save(current=self.project['runs'][2])
        with fitz.open(self.path) as doc:
            self.assertEqual(len(doc),2)
            self.assertTrue(all(p.get_images() and p.get_drawings() for p in doc))
        old=self.path.read_bytes()
        with self.assertRaises(ValueError):self.save()
        self.assertEqual(old,self.path.read_bytes())
