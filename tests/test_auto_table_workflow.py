import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.table_slots import split_comparison_rows


class AutomaticTableTests(unittest.TestCase):
    def test_different_grid_and_words_without_manual_action(self):
        rows=[dict(text=t,score=.98,box=b) for t,b in
              [('比较级',[.32,.11,.44,.13]),('最高级',[.61,.11,.77,.13]),
               ('bright',[.14,.17,.21,.19]),('quiet',[.14,.213,.21,.232])]]
        lines=[[.08,y,.92] for y in (.145,.205,.255)]
        cols=[(x,.1,.255) for x in (.08,.26,.56,.92)]
        a=dict(id='rowA',label='bright',prompt='Write both forms of bright',
               answer='比较级：brighter；最高级：brightest',page=1,confirmed=True,
               bbox=[.27,.15,.91,.2])
        b=dict(a,id='rowB',label='quiet',prompt='Write both forms of quiet',
               answer='参考教师标注',bbox=[.27,.209,.91,.251])
        with patch('core.auto_layout.ocr_rows',return_value=rows), \
             patch('core.auto_layout.answer_lines',return_value=lines), \
             patch('core.structured_layout.verticals',return_value=cols):
            out,count=split_comparison_rows([a,b],[{}])
        self.assertEqual(count,2)
        self.assertEqual([q['answer'] for q in out],['brighter','brightest','',''])
        self.assertEqual([q['confirmed'] for q in out],[True,True,False,False])
        self.assertTrue(all(q['needs_context'] for q in out[2:]))
        self.assertLess(out[0]['write_box'][2],out[1]['write_box'][0])



if __name__=='__main__':unittest.main()
