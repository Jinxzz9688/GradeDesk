"""Export reviewed pages in submission order, independent of printer offsets."""
import copy
import io
from pathlib import Path
import tempfile
import fitz
from core.batching import latest_runs
from core.engine import draw_overlay_pages
from core.image_store import cached_rgb
from core.layout import output_issue


def _compact_jpeg(page):
    buf=io.BytesIO()
    cached_rgb(page).save(buf,format='JPEG',quality=88,optimize=False)
    return buf.getvalue()


def export(project,bid,paper,path,*,marks=None,progress=None):
    runs=latest_runs(project,bid)
    path=Path(path)
    items=[(i,sub) for i,sub in enumerate(project['submissions'])
           if not sub.get('excluded') and sub.get('batch_id')==bid]
    total=len(items)
    with fitz.open() as doc:
        for order,(index,sub) in enumerate(items,1):
            if progress:progress(f'正在导出带原卷批改 PDF（{order}/{total} 份）')
            run=runs.get(index,{})
            if run.get('coordinate_space')!='template':
                raise ValueError(sub['name']+' 请先完成批改')
            for side in sub['mapping']:
                page=run.get('review_pages',{}).get(str(side))
                rows=[r for r in run['results'] if r['page']==side]
                if not page or not rows or any(output_issue(r) for r in rows):
                    raise ValueError(f"{sub['name']} 第 {side} 面需要核对或补齐对齐图")
                draw_overlay_pages(doc,copy.deepcopy(rows),[side],*paper,backgrounds=[_compact_jpeg(page)],marks=marks)
        if not len(doc):raise ValueError('没有可导出的作业')
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,suffix='.pdf') as f:
            temp=Path(f.name)
        try:
            doc.save(temp)
            temp.replace(path)
        finally:temp.unlink(missing_ok=True)
