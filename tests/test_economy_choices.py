import unittest
from core.choices import has_choice_rubric,choice_verdict,scoring_question,choice_key
from core.grading_modes import choice_profile,FLASH_URL
from core.pipeline import safe_teacher_ocr


class EconomyChoices(unittest.TestCase):
    def setUp(self):
        self.q=dict(id='q',type='情景交际',group='情景问答，选择最佳答案。',confirmed=True,
                    layout_source='teacher_ink_v119',answer='B',rubric='B选项符合题意。')
        self.r=dict(transcription='B',answer_bbox=[.2,.2,.6,.6])

    def test_scenario(self):
        score=scoring_question(self.q)
        self.assertTrue(has_choice_rubric(score))
        self.assertIsNone(choice_key(self.q))
        self.assertEqual(choice_verdict(score,self.r)['verdict'],'correct')
        for update in [dict(group='回答问题'),dict(confirmed=False),dict(group='单选或多选'),
                       dict(rubric='B选项或选C'),dict(rubric='A选项符合题意'),dict(prompt='请解释原因')]:
            self.assertFalse(has_choice_rubric(scoring_question({**self.q,**update})))
        self.assertEqual(choice_verdict(score,dict(transcription='BD'))['verdict'],'needs_review')

    def test_no_model_downgrade(self):
        g=dict(url=FLASH_URL,_grading_mode='precise',model='qwen3.8-max')
        self.assertIs(choice_profile(g,g,[self.q]),g)

    def test_teacher_ocr_rejects_doubt(self):
        self.assertTrue(safe_teacher_ocr(self.q,self.r,{},set()))
        for update in [dict(transcription='A'),dict(transcription='AB'),dict(uncertain=True),
                       dict(revision_state='replaced'),dict(answer_bbox=None)]:
            self.assertFalse(safe_teacher_ocr(self.q,{**self.r,**update},{},set()))
        self.assertFalse(safe_teacher_ocr(self.q,self.r,{},set('q')))
        self.assertFalse(safe_teacher_ocr(self.q,self.r,dict(other_choice_box=[0,0,.2,.2]),set()))
