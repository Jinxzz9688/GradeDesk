import { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { api, pickSaveFile } from '../api';
import type { ClassLearningSummary, Classroom } from '../types';
import { Modal } from './Modal';

interface LearningModalProps {
  open: boolean;
  classes: Classroom[];
  onClose: () => void;
  onNotify: (msg: string) => void;
}

export function LearningModal({ open, classes, onClose, onNotify }: LearningModalProps) {
  const [classId, setClassId] = useState('');
  const [studentId, setStudentId] = useState('');
  const [summary, setSummary] = useState<ClassLearningSummary | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    if (!classId && classes.length > 0) {
      setClassId(classes[0].id);
    }
  }, [open, classes, classId]);

  useEffect(() => {
    if (!open || !classId) {
      setSummary(null);
      return;
    }
    setLoading(true);
    setError(null);
    api
      .getClassLearning(classId, studentId || undefined)
      .then(setSummary)
      .catch((e) => setError((e as Error).message))
      .finally(() => setLoading(false));
  }, [open, classId, studentId]);

  const currentClass = classes.find((c) => c.id === classId) ?? null;

  async function handleExportCsv() {
    if (!classId) return;
    const path = await pickSaveFile('导出纵向错因统计 CSV', '纵向错因统计.csv', ['csv']);
    if (!path) return;
    try {
      const scope = studentId
        ? `${currentClass?.name ?? ''} · ${currentClass?.students.find((s) => s.id === studentId)?.name ?? ''}`
        : currentClass?.name ?? '全班';
      const res = await api.exportLearningCsv(classId, path, studentId || undefined, scope);
      onNotify(`已导出学情 CSV：${res.path}`);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return (
    <Modal
      open={open}
      title="班级讲评与个人学情"
      subtitle="基于已归档到本机数据库的历次作业记录，自动聚合错因与个人错题。"
      widthClass="max-w-4xl"
      onClose={onClose}
      footer={
        <>
          <button
            type="button"
            disabled={!summary || summary.total_records === 0}
            onClick={() => void handleExportCsv()}
            className="mr-auto inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
          >
            <Download className="h-3.5 w-3.5 text-teal-600" />
            导出纵向错因 CSV
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-300 bg-white px-4 py-1.5 text-sm font-medium text-slate-700"
          >
            关闭
          </button>
        </>
      }
    >
      {error && (
        <div className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-700">
          {error}
        </div>
      )}

      <div className="mb-4 flex flex-wrap items-center gap-3">
        <select
          value={classId}
          onChange={(e) => {
            setClassId(e.target.value);
            setStudentId('');
          }}
          className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm outline-none focus:border-teal-500"
        >
          {classes.length === 0 && <option value="">暂无班级</option>}
          {classes.map((c) => (
            <option key={c.id} value={c.id}>
              {c.name}
            </option>
          ))}
        </select>

        {currentClass && (
          <select
            value={studentId}
            onChange={(e) => setStudentId(e.target.value)}
            className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm outline-none focus:border-teal-500"
          >
            <option value="">全班汇总</option>
            {currentClass.students.map((st) => (
              <option key={st.id} value={st.id}>
                {st.number ? `${st.number} · ` : ''}{st.name}
              </option>
            ))}
          </select>
        )}
      </div>

      {loading ? (
        <div className="py-12 text-center text-sm text-slate-400">正在加载学情数据…</div>
      ) : !summary || summary.total_records === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-200 py-14 text-center text-sm text-slate-400">
          该范围暂无归档记录。请先在第 5 步完成核对并点击「归档到班级学情库」。
        </div>
      ) : (
        <div className="space-y-5">
          <div className="grid grid-cols-3 gap-3">
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
              <div className="text-xs text-slate-500">已归档题次</div>
              <div className="mt-1 text-xl font-bold text-slate-900">{summary.total_records}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
              <div className="text-xs text-slate-500">错题数</div>
              <div className="mt-1 text-xl font-bold text-red-600">{summary.wrong_count}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
              <div className="text-xs text-slate-500">半对题数</div>
              <div className="mt-1 text-xl font-bold text-amber-700">{summary.partial_count}</div>
            </div>
          </div>

          {Object.keys(summary.tag_counts).length > 0 && (
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="mb-2.5 text-xs font-semibold text-slate-700">错因分布</div>
              <div className="space-y-2">
                {Object.entries(summary.tag_counts)
                  .sort((a, b) => b[1] - a[1])
                  .map(([tag, count]) => {
                    const pct = Math.round((count / Math.max(1, summary.wrong_count)) * 100);
                    return (
                      <div key={tag} className="flex items-center gap-3 text-xs">
                        <span className="w-40 truncate text-slate-700">{tag}</span>
                        <div className="h-2 flex-1 overflow-hidden rounded-full bg-slate-100">
                          <div className="h-full rounded-full bg-[#0D9488]" style={{ width: `${pct}%` }} />
                        </div>
                        <span className="w-16 text-right font-mono text-slate-600">
                          {count} 次 ({pct}%)
                        </span>
                      </div>
                    );
                  })}
              </div>
            </div>
          )}

          <div className="overflow-hidden rounded-xl border border-slate-200">
            <div className="border-b border-slate-100 bg-slate-50 px-4 py-2 text-xs font-semibold text-slate-700">
              错题与半对明细（最近 {summary.wrong_items.length} 条）
            </div>
            <div className="max-h-64 overflow-y-auto">
              <table className="w-full border-collapse text-xs">
                <thead className="sticky top-0 bg-white text-left text-slate-400">
                  <tr>
                    <th className="border-b border-slate-100 px-3 py-2">日期 / 作业</th>
                    <th className="border-b border-slate-100 px-2 py-2">学生</th>
                    <th className="border-b border-slate-100 px-2 py-2">参考答案</th>
                    <th className="border-b border-slate-100 px-2 py-2">学生作答</th>
                    <th className="border-b border-slate-100 px-3 py-2">错因标签</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {summary.wrong_items.map((w, i) => (
                    <tr key={i} className="hover:bg-slate-50">
                      <td className="px-3 py-1.5 text-slate-600">
                        <div className="font-mono text-[10px] text-slate-400">{w.date}</div>
                        <div className="truncate max-w-[140px]">{w.assignment_name}</div>
                      </td>
                      <td className="px-2 py-1.5 font-medium text-slate-800">{w.student_name}</td>
                      <td className="px-2 py-1.5 text-teal-800">{w.expected}</td>
                      <td className="px-2 py-1.5 text-red-600">{w.transcription || '（未作答）'}</td>
                      <td className="px-3 py-1.5">
                        <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] text-amber-800">
                          {w.error_tag}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </Modal>
  );
}
