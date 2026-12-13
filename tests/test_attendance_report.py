import unittest

import fitz
import numpy as np

from core.geometry import encode
from core.project_stats import attendance_summary, project_statistics
from core.stat_sheet import ReportOptions, report_pdf


class AttendanceReportTest(unittest.TestCase):
    def setUp(self):
        cls={'id':'class-1','name':'示例班'}
        self.classes=[{**cls,'students':[dict(id=k,name=n,number=s)
                      for k,n,s in (('1','张示例','01'),('2','李示例','02'),('3','周示例','03'),('4','陈示例','04'))]}]
        self.project=dict(revision=1,runs=[],questions=[dict(id='q',label='1',page=1,confirmed=True,answer='T')],
                          batches=[dict(id='a',classroom=cls,absent_student_ids=['3']),
                                   dict(id='b',classroom=cls)],
                          submissions=[dict(batch_id='a',student_id='1'),dict(batch_id='b',student_id='2'),
                                       dict(batch_id='b',excluded=True,student_id='3')])

    def test_grouped_attendance_excludes_removed_papers_and_clears_duplicate_absence(self):
        group,=attendance_summary(self.project,self.classes,['a','b'])['classes']
        self.assertEqual(group['submitted'],2)
        self.assertEqual([s['name'] for s in group['absent']],['周示例','陈示例'])
        self.project['submissions'].append(dict(batch_id='b',student_id='3'))
        group,=attendance_summary(self.project,self.classes,['a','b'])['classes']
        self.assertEqual([s['name'] for s in group['absent']],['陈示例'])

    def test_unmatched_keeps_unknown_separate_from_confirmed_absence_in_pdf(self):
        self.project['submissions'].append(dict(batch_id='a'))
        stats=project_statistics(self.project,['a','b'])
        stats['attendance']=attendance_summary(self.project,self.classes,['a','b'])
        group,=stats['attendance']['classes']
        self.assertEqual([s['name'] for s in group['absent']],['周示例'])
        self.assertEqual([s['name'] for s in group['unconfirmed']],['陈示例'])
        image=encode(np.full((450,350,3),255,np.uint8))
        data,details=report_pdf([image],stats,(195,270),ReportOptions(False,False,False,attendance=True))
        self.assertEqual(details['pages'],1)
        with fitz.open(stream=data,filetype='pdf') as pdf:
            text=pdf[0].get_text()
            for text_value in ('确认未交','提交状态待确认','周示例','陈示例'):
                self.assertIn(text_value,text)


    def test_dense_front_reserves_bottom_without_adding_a_page(self):
        stats=project_statistics(self.project,['a','b'])
        stats['attendance']=attendance_summary(self.project,self.classes,['a','b'])
        pixels=np.full((450,350,3),255,np.uint8)
        pixels[420:437,30:310]=0
        template=encode(pixels)
        data,details=report_pdf([template,template],stats,(195,270),ReportOptions(False,False,False,attendance=True))
        self.assertEqual(details['pages'],2)
        with fitz.open(stream=data,filetype='pdf') as pdf:
            front=pdf[0];back=pdf[1]
            text=[line for line in front.get_text('blocks') if '确认未交' in line[4]]
            self.assertTrue(text)
            image=front.get_image_rects(front.get_images()[0][0])[0]
            footer=next(span['bbox'] for block in front.get_text('dict')['blocks'] if 'lines' in block
                        for line in block['lines'] for span in line['spans'] if '1/2' in span['text'])
            band_line=next(draw['rect'].y0 for draw in front.get_drawings()
                           if draw['rect'].width>front.rect.width*.8)
            self.assertLess(image.y1,footer[1])
            self.assertLess(footer[3],band_line)
            self.assertLess(band_line,text[0][1])
            self.assertGreater(text[0][1],front.rect.height*.94)
            self.assertNotIn('确认未交',back.get_text())
