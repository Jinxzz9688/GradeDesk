import unittest
from core.batching import append_duplex_pdf,pair_pages
from core.engine import pdf_pages,fitz

class DuplexPDFTest(unittest.TestCase):
    def test_pdf(self):
        with fitz.open() as doc:
            for _ in range(4):
                doc.new_page(width=120,height=180)
            pages=pdf_pages(doc.tobytes(),'test.pdf')
        pending=dict(fronts=[],backs=[],reverse=True)
        append_duplex_pdf(pending,pages)
        self.assertEqual([x['pages'] for x in pair_pages(**pending)],[pages[:2],pages[2:]])
        self.assertFalse(pending['reverse'])

    def test_append(self):
        p=dict(fronts=[1,3],backs=[4,2],reverse=True)
        append_duplex_pdf(p,[5,6])
        self.assertEqual([x['pages'] for x in pair_pages(**p)],[[1,2],[3,4],[5,6]])

    def test_reject(self):
        for f,pages in [([],[]),([],[1,2,3]),([1],[2,3])]:
            p=dict(fronts=f,backs=[],reverse=True)
            with self.assertRaises(ValueError):append_duplex_pdf(p,pages)
            self.assertEqual(p,dict(fronts=f,backs=[],reverse=True))

    def test_class(self):
        p=dict(fronts=[],backs=[],reverse=True)
        append_duplex_pdf(p,list(range(1,89)))
        self.assertEqual([x['pages'] for x in pair_pages(**p)],[[i,i+1] for i in range(1,89,2)])

