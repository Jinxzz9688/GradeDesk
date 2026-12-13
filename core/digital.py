"""Export reviewed pages in submission order, independent of printer offsets."""
import copy
from pathlib import Path
import tempfile
import fitz
from core.batching import latest_runs
from core.engine import overlay_pdf
from core.layout import output_issue


def export(project,bid,paper,path):
    runs=latest_runs(project,bid)
    path=Path(path)
    with fitz.open() as doc:
        for index,sub in enumerate(project['submissions']):
            if sub.get('excluded') or sub.get('batch_id')!=bid:continue
            run=runs.get(index,{})
            if run.get('coordinate_space')!='template':
                raise ValueError(sub['name']+' 请先完成批改')
            for side in sub['mapping']:
                page=run.get('review_pages',{}).get(str(side))
                rows=[r for r in run['results'] if r['page']==side]
                if not page or not rows or any(output_issue(r) for r in rows):
                    raise ValueError(f"{sub['name']} 第 {side} 面需要核对或补齐对齐图")
                data=overlay_pdf(copy.deepcopy(rows),[side],*paper,backgrounds=[page])
                with fitz.open(stream=data,filetype='pdf') as sheet:doc.insert_pdf(sheet)
        if not len(doc):raise ValueError('没有可导出的作业')
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False,suffix='.pdf') as f:
            temp=Path(f.name)
        try:
            doc.save(temp)
            temp.replace(path)
        finally:temp.unlink(missing_ok=True)
