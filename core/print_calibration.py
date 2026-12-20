"""Physical output calibration, deliberately separate from scan registration."""
import math

TOP=35.0
BOTTOM_INSET=35.0


def inset(height):
    return TOP if height>=110 else height/4

def output_calibration(top_x,top_y,bottom_x,bottom_y,paper):
    shifts=[float(v) for v in (top_x,top_y,bottom_x,bottom_y)]
    if not all(math.isfinite(v) and abs(v)<=25 for v in shifts):
        raise ValueError('每项请输入 −25 到 25 毫米之间的数字')
    if paper[1]<70:raise ValueError('纸张高度至少 70 mm')
    if abs(shifts[3]-shifts[1])>.15*(paper[1]-2*inset(paper[1])):
        raise ValueError('上下误差相差过大，请先检查纸型和缩放')
    return shifts


def validate_profile(values,paper):
    shifts=output_calibration(*values[:4],paper)
    if len(values)==4:return shifts
    if len(values)!=6 or not all(math.isfinite(t) and abs(t)<=.025 for t in values[4:]):
        raise ValueError('横向缩放或歪斜超限，请检查纸型和扫描裁边')
    return shifts+list(values[4:])


def command_point(x,y,paper,shifts):
    """Inverse of the measured printer response; x/y and shifts are mm."""
    if shifts is None:return x,y
    dx0,dy0,dx1,dy1=shifts[:4]
    top=inset(paper[1])
    span=paper[1]-2*inset(paper[1])
    if len(shifts)==6:
        # X and Y drift per mm across the sheet, relative to the centre line.
        a,c=shifts[4:]
        b=(dx1-dx0)/span
        d=1+(dy1-dy0)/span
        u=x-paper[0]/2-dx0
        v=y-top-dy0
        det=(1+a)*d-b*c
        return paper[0]/2+(u*d-v*b)/det,top+((1+a)*v-c*u)/det
    sent_y=(y-dy0+top*(dy1-dy0)/span)/(1+(dy1-dy0)/span)
    sent_x=x-dx0-(sent_y-top)*(dx1-dx0)/span
    return sent_x,sent_y


def _face_calibration(settings,side,paper):
    data=settings.get('print_geometry',{}).get(str(side),{})
    if data.get('paper')!=list(paper) or data.get('printer')!=settings.get('printer_name',''):
        from core.paper_setup import profile
        return profile(settings,side,paper)
    shifts=data.get('shifts')
    if not isinstance(shifts,list) or len(shifts) not in (4,6):return None
    return validate_profile(shifts,paper)


def calibration_source(settings,side,paper):
    """Only fall back when no matching face-specific calibration exists."""
    from core.paper_setup import profile
    # Shared measurements take precedence over old face-specific project shifts.
    shared=profile(settings,0,paper)
    if shared is not None:return 1,shared
    for face in (side,3-side) if side in (1,2) else (side,):
        shifts=_face_calibration(settings,face,paper)
        if shifts is not None:return face,shifts
    return None,None


def saved_calibration(settings,side,paper):
    return calibration_source(settings,side,paper)[1]
