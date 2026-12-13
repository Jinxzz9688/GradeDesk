"""Physical output calibration, deliberately separate from scan registration."""
import math

TOP=35.0
BOTTOM_INSET=35.0


def output_calibration(top_x,top_y,bottom_x,bottom_y,paper):
    shifts=[float(v) for v in (top_x,top_y,bottom_x,bottom_y)]
    if not all(math.isfinite(v) and abs(v)<=25 for v in shifts):
        raise ValueError('每项请输入 −25 到 25 毫米之间的数字')
    if paper[1]<=TOP+BOTTOM_INSET:raise ValueError('纸张过短，无法使用上下双点校准')
    if abs(shifts[3]-shifts[1])>.15*(paper[1]-TOP-BOTTOM_INSET):
        raise ValueError('上下误差相差过大，请先检查纸型和缩放')
    return shifts


def command_point(x,y,paper,shifts):
    """Inverse of the measured printer response; x/y and shifts are mm."""
    if shifts is None:return x,y
    dx0,dy0,dx1,dy1=shifts
    span=paper[1]-TOP-BOTTOM_INSET
    sent_y=(y-dy0+TOP*(dy1-dy0)/span)/(1+(dy1-dy0)/span)
    sent_x=x-dx0-(sent_y-TOP)*(dx1-dx0)/span
    return sent_x,sent_y


def saved_calibration(settings,side,paper):
    data=settings.get('print_geometry',{}).get(str(side),{})
    if data.get('paper')!=list(paper) or data.get('printer')!=settings.get('printer_name',''):return None
    shifts=data.get('shifts')
    if not isinstance(shifts,list) or len(shifts)!=4:return None
    return output_calibration(*shifts,paper)
