"""Project-wide, reviewed-result statistics (one equal-weight point per item)."""
import csv
import re
from collections import Counter
from pathlib import Path

from core.marks import DECIDED, score


def band(correct, count):
    return 100 if correct == count else int(correct * 10 // count) * 10


def band_name(n):
    return '100%' if n == 100 else f'{n}-{n + 9}%'


def percentage(value):
    return '—' if value is None else f'{value:.1%}'


ALL_BATCHES='全部批次'


def report_batches(project):
    labels={}
    for sub in project['submissions']:
        key=sub.get('batch_id') or ''
        if not sub.get('excluded'):labels.setdefault(key,sub.get('batch_name',key or '未分批扫描'))
    for batch in project.get('batches',[]):
        if batch['id'] in labels:labels[batch['id']]=batch.get('name',batch['id'])
    return labels


def save_stat_group(groups,name,keys):
    name=' '.join(name.split())
    if not name or name==ALL_BATCHES or len(name)>32:
        raise ValueError('请输入不超过 32 字的名称，且不能使用「全部批次」。')
    if not keys:raise ValueError('请至少选一个批次。')
    groups[name]=list(dict.fromkeys(keys))
    return name


def project_statistics(project,batch_ids=None,name=ALL_BATCHES):
    questions = project.get('questions', [])
    if not questions:
        raise ValueError('当前项目还没有试题。')
    revision = project['revision']
    chosen=None if batch_ids is None else set(batch_ids)
    active={i for i,s in enumerate(project['submissions']) if not s.get('excluded')
            and (chosen is None or (s.get('batch_id') or '') in chosen)}
    latest = {}
    for run in project.get('runs', []):
        if run.get('revision') == revision and not run.get('comparison_only') and run.get('submission') in active:
            latest[run['submission']] = run
    from core.choice_stats import options,selected
    selections={q['id']:dict.fromkeys((*options(q),'未答','不明'),0) for q in questions if options(q)}
    counts = Counter()
    fully_reviewed = []
    for run in latest.values():
        rows = {r['id']: r for r in run['results']}
        correct = reviewed = 0
        for q in questions:
            r = rows.get(q['id'], {})
            if (r.get('reviewed') and not r.get('position_pending') and not r.get('geometry_review')
                    and r.get('verdict') in DECIDED and r.get('page') == q['page']):
                # A blank is an assessed wrong answer, not a missing review.
                if q['id'] in selections:
                    dist=selections[q['id']]
                    for key in selected(q,r) or ['未答' if r.get('is_blank') else '不明']:
                        dist[key]+=1
                value=score(r)
                counts[(q['id'],value)]+=1
                reviewed += 1
                correct += value
        if reviewed == len(questions):
            fully_reviewed.append(correct)
    items = []
    for i,q in enumerate(questions,1):
        correct,partial,wrong=(counts[(q['id'],value)] for value in (1,.5,0))
        n=correct+partial+wrong
        items.append(dict(question=q,ordinal=i,choice_counts=selections.get(q["id"]),correct=correct,partial=partial,wrong=wrong,reviewed=n,
                          pending=len(active)-n,rate=(correct+.5*partial)/n if n else None))
    averages = sum(fully_reviewed)/len(fully_reviewed) if fully_reviewed else None
    distribution = Counter(band(n,len(questions)) for n in fully_reviewed)
    batches = {project['submissions'][i].get('batch_id') for i in active}
    return dict(name=name,items=items, papers=len(active), batches=len(batches), complete=len(fully_reviewed),
                pending=len(active)-len(fully_reviewed), average=averages,
                mean_rate=averages/len(questions) if averages is not None else None,
                bands=[(n,distribution[n]) for n in range(100,-1,-10)])


def attendance_summary(project,classrooms,batch_ids=None):
    """Report absence within the selected assignment batches, using local bindings."""
    from core.classrooms import ordered_students

    scope=None if batch_ids is None else set(batch_ids)
    selected=[b for b in project.get('batches',[]) if scope is None or b['id'] in scope]
    by_batch={b['id']:b for b in selected}
    papers={bid:[] for bid in by_batch}
    unassigned=0
    for sub in project['submissions']:
        bid=sub.get('batch_id') or ''
        if sub.get('excluded') or (scope is not None and bid not in scope):
            continue
        if bid in papers and by_batch[bid].get('classroom'):
            papers[bid].append(sub)
        else:
            unassigned+=1
    roster={c['id']:c for c in classrooms}
    groups={}
    for batch in selected:
        room=batch.get('classroom') or {}
        if not room.get('id'):
            continue
        group=groups.setdefault(room['id'],{'name':room.get('name','班级'),'batches':[]})
        group['batches'].append(batch)
    items=[]
    for cid,group in groups.items():
        room=roster.get(cid)
        students=ordered_students(room['students']) if room else []
        if not students:
            items.append({'name':group['name'],'roster_unavailable':True})
            continue
        valid={s['id'] for s in students}
        present=set()
        declared=set()
        pending=0
        has_papers=False
        for batch in group['batches']:
            declared.update(batch.get('absent_student_ids',()))
            count=Counter()
            for sub in papers[batch['id']]:
                has_papers=True
                sid=sub.get('student_id')
                if sid in valid:
                    count[sid]+=1
                else:
                    pending+=1
            present.update(count)
            pending+=sum(n-1 for n in count.values())
        remaining=valid-present
        absent=remaining & declared if pending or unassigned or not has_papers else remaining
        def names(ids):
            return [{'name':s['name'],'number':s.get('number','')} for s in students if s['id'] in ids]
        items.append({'name':room.get('name') or group['name'],'submitted':len(present),'total':len(students),
                      'absent':names(absent),'unconfirmed':names(remaining-absent),'unpaired_papers':pending})
    return {'classes':items,'unassigned_papers':unassigned} if items else None


def _cell(text):
    value = str(text)
    return "'" + value if re.match(r'^\s*[=+@-]',value) or value.startswith(('\t','\r','\n')) else value


def write_project_csv(path, stats):
    with Path(path).open('w',encoding='utf-8-sig',newline='') as out:
        write=csv.writer(out).writerow
        has_partial=any(i.get('partial') for i in stats['items'])
        rates=['正确率（已审核，半对计半分）','半对'] if has_partial else ['正确率（已审核）']
        write(['题号','页码','题号ID','标准答案（已确认）','判对','判错','已审核','待审核或未完成',*rates])
        for i in stats['items']:
            q=i['question']
            write([_cell(q.get('label',q['id'])),q['page'],_cell(q['id']),
                   _cell(q.get('answer','')) if q.get('confirmed') and not q.get('needs_context') else '',
                   i['correct'],i['wrong'],i['reviewed'],i['pending'],percentage(i['rate']),
                   *([i.get('partial',0)] if has_partial else [])])
        write([])
        write(['全卷汇总','人数或数值'])
        write(['统计范围',_cell(stats.get('name',ALL_BATCHES))])
        write(['合并扫描批次',stats['batches']])
        write(['有效作业',stats['papers']])
        write(['整卷已审核（纳入分布）',stats['complete']])
        write(['整卷待审核或未完成',stats['pending']])
        write(['每卷满分（每题1分）',len(stats['items'])])
        write(['平均分',f'{stats["average"]:.2f}' if stats['average'] is not None else '—'])
        write(['平均正确率',percentage(stats['mean_rate'])])
        write([])
        write(['个人正确率分段（按未四舍五入的比值）','人数'])
        for n,count in stats['bands']:
            write([band_name(n),count])
