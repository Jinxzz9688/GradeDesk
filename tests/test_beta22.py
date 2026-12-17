import unittest
from core.print_geometry import check_print_frame

class Trim(unittest.TestCase):
    def test_verified_teacher_scan(self):
        template=dict(report_teacher_sheet=True,pdf_mm=[193.38,270],native_fields=[])
        reg=dict(alignment_checked=True,accepted=True,source_size=[2284,3189],target_size=[2276,3189])
        def check(t=template,r=reg,paper=(195,270),space='template'):
            check_print_frame(dict(coordinate_space=space,registrations={'1':r}),t,1,paper)
        check()
        for change in [dict(r=dict(reg,accepted=False)),dict(r=dict(reg,alignment_checked=False)),
                       dict(r=dict(reg,target_size=[2100,3189])),dict(t=dict(template,report_teacher_sheet=False)),
                       dict(t=dict(template,native_fields=[1])),dict(paper=(210,297)),dict(space='scan'),
                       dict(r=dict(reg,print_frame={'paper_mm':[210,297]}))]:
            with self.assertRaises(ValueError):check(**change)
