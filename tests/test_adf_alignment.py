import os
from pathlib import Path
import unittest

import cv2
import numpy as np

from core.alignment_refinement import refine_alignment
from core.geometry import decode,encode
from core.ink import _supported
from core.scan_alignment import prepare_submission
from core.project_store import load_project


W,H=780,1080
PAPER=[195,270]


def make_sheet(seed=89):
    rng=np.random.default_rng(seed)
    image=np.full((H,W,3),255,np.uint8)
    qs=[];marks=[]
    for row in range(10):
        y=151+82*row
        for col,x in enumerate((90,405)):
            key=f'{row+1}-{col+1}'
            text=''.join(rng.choice(list('ACDEFGHJKLMNPQRSTUV23456789'),size=9))
            cv2.putText(image,text,(x,y),cv2.FONT_HERSHEY_SIMPLEX,.67,
                        (0,0,0),2,cv2.LINE_AA)
            qs.append(dict(id=key,page=1,label=key,prompt_bbox=[x/W,(y-20)/H,(x+145)/W,(y+5)/H],
                           write_box=[(x+160)/W,(y-19)/H,(x+224)/W,(y+12)/H]))
            marks.append((x+184,y-3))
    cv2.putText(image,'HEADER',(153,24),cv2.FONT_HERSHEY_SIMPLEX,.65,(0,0,0),2)
    return image,qs,marks


class AdfAlignmentTests(unittest.TestCase):
    def align(self,template,scan,qs):
        delivery=prepare_submission([dict(encode(template),pdf_mm=PAPER)],
                                    {'pages':[encode(scan)],'mapping':[1]},qs)
        return delivery[1]

    def test_large_shift_and_ten_degree_tilt(self):
        ref,qs,marks=make_sheet()
        ink=ref.copy()
        for x,y in marks:cv2.circle(ink,(x,y),4,(245,10,20),-1)
        transform=cv2.getRotationMatrix2D((W/2,H/2),-10,1)
        transform[:,2]+=[190,85]
        scan=cv2.warpAffine(ink,transform,(W+350,H+210),borderValue=(255,255,255))
        aligned,reg=self.align(ref,scan,qs)
        im=decode(aligned)
        self.assertEqual(im.shape,ref.shape)
        for x,y in marks:
            self.assertGreater(im[y,x,0],220)
            self.assertLess(im[y,x,1],40)
        self.assertTrue(reg['alignment_checked'])

    def test_smooth_non_linear_feed_is_measured_and_corrected(self):
        ref,qs,marks=make_sheet()
        ink=ref.copy()
        for x,y in marks:cv2.circle(ink,(x,y),4,(240,12,20),-1)
        y,x=np.mgrid[:H,:W].astype(np.float32)
        rows=np.arange(H)
        warped=rows+H*.025*np.sin(2*np.pi*rows/H)
        source=np.interp(y,warped,rows).astype(np.float32)
        scan=cv2.remap(ink,x,source,cv2.INTER_LINEAR,borderValue=(255,255,255))
        page,reg=self.align(ref,scan,qs)
        self.assertIn('feed_bands',reg)
        self.assertEqual(len(reg['verified_questions']),len(qs))
        im=decode(page)
        for x,y in marks:
            patch=im[y-6:y+7,x-4:x+5]
            ys,xs=np.nonzero((patch[:,:,0]>200)&(patch[:,:,1]<60))
            self.assertGreater(len(xs),12)
            self.assertAlmostEqual(float(ys.mean()),6,delta=3)

    def test_header_crop_passes_and_answer_crop_fails(self):
        ref,qs,_=make_sheet()
        _,reg=self.align(ref,ref[36:],qs)
        self.assertIn('alignment_note',reg)
        with self.assertRaisesRegex(ValueError,'10-[12].*答题区'):
            self.align(ref,ref[:864],qs)

    def last_answer_scan(self,*,missing_print=False):
        ref,qs,marks=make_sheet()
        ink=ref.copy()
        if missing_print:
            ink[790:930,355:]=255
        else:
            # The last answer loses its only coarse check tile, but adjacent print survives.
            cv2.putText(ink,'8',(467,888),cv2.FONT_HERSHEY_SIMPLEX,1.6,(0,0,0),5,cv2.LINE_AA)
        x,y=marks[-1]
        cv2.circle(ink,(x,y),4,(240,12,20),-1)
        yy,xx=np.indices((H,W),dtype=np.float32)
        scan=cv2.remap(ink,xx,yy+7*np.sin(yy/145),cv2.INTER_LINEAR,borderValue=(255,255,255))
        return ref,scan,qs,(x,y)

    def test_handwriting_over_one_print_anchor_still_aligns_last_answer(self):
        ref,scan,qs,(x,y)=self.last_answer_scan()
        page,reg=self.align(ref,scan,qs)
        self.assertTrue(reg['alignment_checked'])
        self.assertEqual(reg['verified_questions'],[q['id'] for q in qs])
        aligned=decode(page)
        ys,xs=np.nonzero((aligned[:,:,0]>200)&(aligned[:,:,1]<60))
        self.assertGreater(len(xs),12)
        self.assertAlmostEqual(float(xs.mean()),x,delta=3)
        self.assertAlmostEqual(float(ys.mean()),y,delta=3)

    def test_dense_retry_rejects_missing_print_around_last_answer(self):
        ref,scan,qs,_=self.last_answer_scan(missing_print=True)
        with self.assertRaisesRegex(ValueError,'第1面对齐未通过'):
            self.align(ref,scan,qs)

    def test_same_size_alone_cannot_authorize_dense_retry(self):
        ref,scan,qs,_=self.last_answer_scan()
        size_only=dict(matrix=[[1,0,0],[0,1,0]])
        with self.assertRaisesRegex(ValueError,'缺少独立一致的印刷定位'):
            refine_alignment(None,None,size_only,qs,arrays=(ref,scan))

    def test_different_printed_page_rejected_and_upside_down_accepted(self):
        ref,qs,_=make_sheet()
        other,_,_=make_sheet(531)
        with self.assertRaises(ValueError):
            self.align(ref,other,qs)
        page,reg=self.align(ref,cv2.rotate(ref,cv2.ROTATE_180),qs)
        self.assertEqual(reg.get('rotation'),180)
        self.assertEqual(decode(page).shape,ref.shape)


@unittest.skipUnless(os.environ.get('GRADEDESK_U4_SAMPLE'),'需要 U4 原卷')
class OriginalAdfTests(unittest.TestCase):
    def test_p016_full_alignment_without_moving_template_coordinates(self):
        p=load_project(Path(os.environ['GRADEDESK_U4_SAMPLE']))
        pages=prepare_submission(p['blank'],p['submissions'][15],p['questions'])
        self.assertEqual(set(pages),{1,2})
        page,reg=pages[2]
        self.assertIn('feed_bands',reg)
        a=decode(page)
        self.assertEqual(a.shape,decode(p['blank'][1]).shape)
        valid=_supported(a,reg);h,w=valid.shape
        for q in p['questions']:
            if q['page']!=2:continue
            x,y,u,v=q['write_box']
            self.assertTrue(valid[int(y*h):round(v*h),int(x*w):round(u*w)].all(),q['id'])
        self.assertEqual(set(reg['verified_questions']),{q['id'] for q in p['questions'] if q['page']==2})

    def test_feed_registration_does_not_change_print_geometry(self):
        import fitz
        from core.batching import print_plan
        from core.engine import overlay_pdf

        common=dict(submission=0,revision=1,coordinate_space='template',
                    results=[dict(id='a',page=1,verdict='correct',reviewed=True,
                                  mark_box=[.2,.3,.24,.32])])
        ref,_,_=make_sheet()
        page=dict(encode(ref),pdf_mm=PAPER,paper_reference='physical_blank_v093')
        project=dict(blank=[page],settings={'paper':PAPER},revision=1,
                     submissions=[dict(id='s',name='001',pages=[page],mapping=[1],batch_id='b')])
        drawn=[]
        for registration in ({'alignment_checked':True},
                             {'alignment_checked':True,'feed_bands':[[0,1],[[4,8,0,0],[0,-4,0,0]]],
                              'matrix':[[1,0,91],[0,1,-36]]}):
            project['runs']=[{**common,'registrations':{'1':registration}}]
            plan=print_plan(project,'b',1,require_calibration=False)[0]
            self.assertIsNone(plan['projection'])
            pdf=overlay_pdf(plan['rows'],[1],*PAPER,projection=plan['projection'])
            with fitz.open(stream=pdf,filetype='pdf') as doc:
                drawn.append(doc[0].get_drawings())
        self.assertEqual(drawn[0],drawn[1])

    def test_p016_swapped_faces_are_rejected(self):
        p=load_project(Path(os.environ['GRADEDESK_U4_SAMPLE']))
        scan=p['submissions'][15]
        swapped={**scan,'pages':scan['pages'][::-1]}
        with self.assertRaisesRegex(ValueError,'第1面对齐未通过'):
            prepare_submission(p['blank'],swapped,p['questions'])
