import json,unittest
from unittest.mock import patch
import fitz
import numpy as np

from core.geometry import encode
from core.engine import overlay_pdf
from core.pipeline import grade_template
from core.print_geometry import check_print_frame, physical_box, prepare_print_pdf
from core.table_slots import split_comparison_rows


class TablePaperTests(unittest.TestCase):
    def test_existing_table_splits_into_cells_once(self):
        page={'name':'blank'}
        rows=[{'text':text,'score':.99,'box':box} for text,box in
              [('Comparative',[.36,.10,.51,.115]),('Superlative',[.66,.1,.83,.115]),
               ('ast',[.2,.136,.25,.151])]]
        lines=[[.1,y,.92] for y in (.125,.156,.187)]
        vs=[(x,.08,.19) for x in (.1,.33,.62,.92)]
        question={'id':'q','label':'fast','page':1,'prompt':'Base Form: fast',
                  'answer':'faster; fastest','confirmed':True,'bbox':[.34,.13,.91,.15]}
        with patch('core.auto_layout.ocr_rows',return_value=rows), \
             patch('core.auto_layout.answer_lines',return_value=lines), \
             patch('core.structured_layout.verticals',return_value=vs):
            children,n=split_comparison_rows([question],[page])
            self.assertEqual(n,1)
            self.assertEqual([q['label'] for q in children],['fast · 比较级','fast · 最高级'])
            self.assertEqual([q['answer'] for q in children],['faster','fastest'])
            self.assertTrue(all(q['confirmed'] for q in children))
            self.assertLess(children[0]['write_box'][2],children[1]['write_box'][0])
            self.assertEqual(split_comparison_rows(children,[page]),(children,0))

    def test_cell_verdicts_and_marks_stay_separate_on_physical_sheet(self):
        template=encode(np.full((297,210,3),255,np.uint8));template['pdf_mm']=[210,297]
        scan=encode(np.full((270,195,3),255,np.uint8));scan['pdf_mm']=[195,270]
        paper=[195,270]
        frame={'matrix':[[.88,0,7],[0,.88,2]],'source_size':[210,297],
               'target_size':[195,270],'paper_mm':paper}
        qs=[dict(id=str(i),page=1,label=label,type='填空',prompt=label,answer=ans,rubric=f'仅按此格{label}的可接受拼写判分',slot_name=label,
                 write_box=box,answer_slot=i,literal_options=[ans])
            for i,label,ans,box in ((1,'比较级','bigger',[.31,.21,.57,.24]),(2,'最高级','biggest',[.6,.21,.88,.24]))]
        trans={'items':[dict(id=str(i),transcription='bigger',is_blank=False,
                             answer_bbox=[.15,.2,.8,.8],uncertain=False) for i in (1,2)]}
        with patch('core.pdf_reference.register_clean',return_value=(template,{})), \
             patch('core.engine.call_model',return_value=(json.dumps(trans),{})) as model:
            run=grade_template({},qs,[template],{'pages':[scan],'mapping':[1]},paper,lambda r:None,paper_frames={1:frame})
            self.assertEqual(model.call_count,1)  # local comparison needs no separate model verdict
        self.assertEqual([r['verdict'] for r in run['results']],['correct','incorrect'])
        self.assertEqual(run['review_pages']['1']['name'],'已映射到实际纸面的审核图')
        for q,r in zip(qs,run['results']):
            slot=physical_box(q['write_box'],frame)
            self.assertEqual(r['slot_box'],slot)
            self.assertGreaterEqual(r['mark_box'][0],slot[0])
            self.assertLessEqual(r['mark_box'][2],slot[2])
            r['reviewed']=True
        check_print_frame(run,template,1,paper)
        with self.assertRaisesRegex(ValueError,'旧批注'):
            check_print_frame({},template,1,paper)
        with fitz.open(stream=overlay_pdf(run['results'],[1],*paper),filetype='pdf') as doc:
            prepare_print_pdf(doc,paper)
            self.assertIn('/PrintScaling/None',doc.xref_get_key(doc.pdf_catalog(),'ViewerPreferences')[1].replace(' ',''))
            self.assertFalse(doc[0].get_images())
            self.assertAlmostEqual(doc[0].rect.height*25.4/72,270,places=3)

if __name__=='__main__':unittest.main()
