import unittest
import tempfile
import threading
from pathlib import Path
from http.client import HTTPConnection
import fitz
import cv2
import numpy as np
from core.mobile import Receiver,correct_photo
from core.equipment import paper_mm,paper_label
from core.digital import export
from core.geometry import encode


class PreviewTests(unittest.TestCase):
    def test_size(self):
        for size in ([210,297],[180,265],[297,420]):
            self.assertEqual(paper_mm(paper_label(size)),size)
        with self.assertRaises(ValueError):paper_mm('0x200')

    def test_page(self):
        image=np.zeros((600,460,3),np.uint8)
        cv2.fillConvexPoly(image,np.int32([[44,40],[420,50],[395,550],[55,560]]),(190,190,190))
        result=correct_photo(image,[210,297])
        self.assertAlmostEqual(result.shape[1]/result.shape[0],210/297,places=2)
        self.assertGreater(result.mean(),220)

    def test_upload(self):
        with tempfile.TemporaryDirectory() as folder,Receiver('127.0.0.1',folder) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                image=cv2.imencode('.png',np.zeros((50,50,3),np.uint8))[1].tobytes()
                for route,data,status in [('/',image,404),(server.route,b'x',400),(server.route,image,200)]:
                    conn=HTTPConnection(*server.server_address,timeout=4)
                    conn.request('POST',route,data)
                    self.assertEqual(conn.getresponse().status,status)
                    conn.close()
                self.assertEqual(server.files[0].read_bytes(),image)
            finally:server.shutdown()

    def test_pdf(self):
        page=encode(np.full((300,210,3),255,np.uint8))
        row=dict(id='Q1',page=1,verdict='correct',reviewed=True,mark_box=[.2,.3,.4,.5])
        run=dict(submission=0,revision=1,coordinate_space='template',review_pages={'1':page},results=[row])
        project=dict(submissions=[dict(batch_id='b',mapping=[1],name='001')],revision=1,runs=[run])
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'batch.pdf'
            export(project,'b',[210,297],path)
            with fitz.open(path) as doc:
                self.assertTrue(doc[0].get_images())
                self.assertTrue(doc[0].get_drawings())
            row['reviewed']=False
            export(project,'b',[210,297],path)
            row['geometry_review']=True
            with self.assertRaises(ValueError):export(project,'b',[210,297],path)
