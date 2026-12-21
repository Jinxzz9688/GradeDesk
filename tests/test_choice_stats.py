import unittest
import fitz
from core.project_stats import project_statistics
from core.choice_stats import selected,record_choices
from core.stat_sheet import render_choices

class Distribution(unittest.TestCase):
    q=dict(id='q',page=1,type='单选题',answer='B',confirmed=True,option_letters=['A','B','C'])
    def test_live_and_manual(self):
        row=dict(id='q',transcription='（ｃ）',verdict='incorrect')
        record_choices([self.q],dict(results=[row]))
        self.assertEqual(row['student_choices'],['C'])
        row.update(transcription='A')
        self.assertEqual(selected(self.q,row),['A'])
        self.assertEqual(selected(self.q,dict(transcription='AB')),[])
        self.assertEqual(selected(dict(self.q,type='多选题'),dict(transcription='A B')),['A','B'])

    def test_scope_and_appendix(self):
        def run(i,s,**kw):
            r=dict(id='q',page=1,transcription=s,reviewed=True,verdict='incorrect')
            r.update(kw)
            return dict(submission=i,revision=1,results=[r])
        p=dict(questions=[self.q],revision=1,submissions=[{}]*5+[dict(excluded=True)],runs=[
            run(0,'B'),run(0,'A'),run(1,'A'),run(2,'',is_blank=True),run(3,'X'),run(4,'C',reviewed=False),run(5,'C')])
        stats=project_statistics(p)
        self.assertEqual(stats['items'][0]['choice_counts'],{'A':2,'B':0,'C':0,'未答':1,'不明':1})
        with fitz.open() as doc:
            render_choices(doc,fitz.Font('china-s'),[195,270],stats,(0,0,0))
            self.assertEqual(len(doc),1)
            self.assertIn('A2人',''.join(doc[0].get_text().split()))

    def test_inline_position(self):
        from core.choice_stats import capture_options,locate_options
        from core.stat_sheet import Canvas,draw_counts
        q=dict(self.q,report_letters=['A','B','C'],option_boxes={k:[x,300,x+20,330] for k,x in zip('ABC',[100,400,700])})
        capture_options(q)
        item=dict(question=q,choice_counts={'A':3,'B':10,'C':0})
        boxes=locate_options({},[item])['q']
        with fitz.open() as doc:
            page=doc.new_page(width=500,height=700)
            c=Canvas(page,fitz.Font('china-s'),frame=page.rect)
            self.assertTrue(draw_counts(c,item,boxes,(1,0,0)))
            c.finish()
            for word,x in zip(['3人','10人','0人'],[50,200,350]):
                self.assertAlmostEqual(page.search_for(word)[-1].x1,x-2,delta=1)

    def test_legacy_ocr(self):
        from core.choice_stats import locate_options
        from unittest.mock import patch
        item=dict(question=dict(self.q,write_box=[.1,.1,.2,.12]),choice_counts={'A':0,'B':1,'C':0})
        rows=[dict(text=k+'. word',score=.98,box=[x,.15,x+.1,.17]) for k,x in zip('ABC',[.1,.35,.6])]
        with patch('core.auto_layout.ocr_rows',return_value=rows):
            self.assertIn('q',locate_options({},[item]))
            rows.append(rows[0])
            self.assertFalse(locate_options({},[item]))

    def test_model_report(self):
        from core.option_locator import match
        boxes=[dict(label=k,bbox_2d=[x,200,x+20,245]) for k,x in zip('ABC',[80,370,720])]
        regions=[(self.q,.3,.5)]
        def read():
            return match({'questions':boxes},(0,.3,1,.5),regions,[dict(text='A. Test',score=.99,box=[.079,.34,.2,.35])])
        self.assertEqual(read()['q']['A'][0],.079)
        self.assertAlmostEqual(read()['q']['B'][1],.34)
        boxes.append(boxes[0])
        self.assertFalse(read())
