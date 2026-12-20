import { useCallback, useEffect, useState } from 'react';
import {
  Archive,
  Award,
  CheckCircle2,
  Download,
  ExternalLink,
  Eye,
  FileSpreadsheet,
  FileText,
  GraduationCap,
  Printer,
  SlidersHorizontal,
} from 'lucide-react';
import { api, pickFolder, pickSaveFile } from '../api';
import type { PrintState, WorkspaceState } from '../types';
import { Modal } from './Modal';

interface Step5PrintViewProps {
  state: WorkspaceState;
  onStateChange: (next: WorkspaceState) => void;
  onNotify: (msg: string) => void;
  onOpenEquipment: () => void;
  onOpenLearning: () => void;
}

export function Step5PrintView({
  state,
  onStateChange,
  onNotify,
  onOpenEquipment,
  onOpenLearning,
}: Step5PrintViewProps) {
  const [data, setData] = useState<PrintState | null>(null);
  const [batchId, setBatchId] = useState('');
  const [numbers, setNumbers] = useState('');
  const [reverseFace, setReverseFace] = useState<Record<number, boolean>>({ 1: false, 2: false });
  const [duplexMode, setDuplexMode] = useState<'duplexlong' | 'duplexshort'>('duplexlong');
  const [duplexReverse, setDuplexReverse] = useState(false);

  // Report options
  const [repAnswers, setRepAnswers] = useState(true);
  const [repChoices,setRepChoices]=useState(false);
  const [repAttendance,setRepAttendance]=useState(false);
  const [repRates, setRepRates] = useState(true);
  const [repSummary, setRepSummary] = useState(true);

  // Calibration modal
  const [calOpen, setCalOpen] = useState(false);
  const [calSide, setCalSide] = useState(1);
  const [calShifts, setCalShifts] = useState<[string, string, string, string]>(['0', '0', '0', '0']);

  // Archive modal
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [archiveName, setArchiveName] = useState('');
  const [archiveDate, setArchiveDate] = useState(() => new Date().toISOString().slice(0, 10));

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (targetBatch?: string) => {
    try {
      const res = await api.getPrintState(targetBatch || undefined);
      setData(res);
      setBatchId(res.batch_id);
      const activeBatch = res.batches.find((b) => b.id === res.batch_id);
      if (activeBatch) setArchiveName(activeBatch.name);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    void load(batchId || undefined);
  }, [load, state.project.id, state.project.revision]);

  useEffect(() => {
    const face = data?.faces.find((f) => f.side === calSide);
    if (face?.calibration && face.calibration.length >= 4) {
      setCalShifts([
        String(face.calibration[0]),
        String(face.calibration[1]),
        String(face.calibration[2]),
        String(face.calibration[3]),
      ]);
    } else {
      setCalShifts(['0', '0', '0', '0']);
    }
  }, [calSide, data, calOpen]);

  async function runAction(fn: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleExportDigital(annotated: boolean) {
    if (!batchId) return;
    const defaultName = annotated ? '作业_原卷带批注.pdf' : '作业_扫描原卷.pdf';
    const path = await pickSaveFile('导出作业 PDF', defaultName, ['pdf']);
    if (!path) return;
    await runAction(async () => {
      const res = await api.exportDigitalPdf({
        batch_id: batchId,
        path,
        annotated,
        numbers: numbers.trim(),
        open_after: true,
      });
      onNotify(`已导出 PDF：${res.path}`);
    });
  }

  async function handleFaceAction(side: number, action: 'preview' | 'export' | 'print') {
    if (!batchId) return;
    let folder: string | null = null;
    if (action === 'export') {
      folder = await pickFolder('选择仅批注 PDF 输出文件夹');
      if (!folder) return;
    }
    if (action === 'print' && !data?.printer_ready) {
      onOpenEquipment();
      return;
    }
    if (action === 'print' && !window.confirm(`确认将「${side === 1 ? '正面' : '背面'}仅批注」发送到打印机 ${data?.printer_name}（100% 实际大小）？`)) {
      return;
    }
    await runAction(async () => {
      const res = await api.facePdfAction({
        batch_id: batchId,
        side,
        action,
        folder,
        mode: 'simplex',
        reverse: Boolean(reverseFace[side]),
      });
      if (res.print) setData(res.print);
      if (res.state) onStateChange(res.state);
      onNotify(
        action === 'preview'
          ? '已打开仅批注 PDF 预览'
          : action === 'print'
            ? `已提交单面套印至 ${data?.printer_name}`
            : `已导出至 ${res.path}`,
      );
    });
  }

  async function handleDuplexAction(action: 'preview' | 'export' | 'print') {
    if (!batchId) return;
    let folder: string | null = null;
    if (action === 'export') {
      folder = await pickFolder('选择双面交错仅批注 PDF 输出文件夹');
      if (!folder) return;
    }
    if (action === 'print' && !data?.printer_ready) {
      onOpenEquipment();
      return;
    }
    const modeLabel = duplexMode === 'duplexlong' ? '长边翻页' : '短边翻页';
    if (
      action === 'print' &&
      !window.confirm(`确认生成「正背交替双面仅批注 PDF」并发送到打印机 ${data?.printer_name}（${modeLabel}，100% 实际大小）？`)
    ) {
      return;
    }
    await runAction(async () => {
      const res = await api.duplexPdfAction({
        batch_id: batchId,
        action,
        folder,
        mode: duplexMode,
        reverse: duplexReverse,
      });
      if (res.print) setData(res.print);
      if (res.state) onStateChange(res.state);
      onNotify(
        action === 'preview'
          ? '已打开双面交错仅批注 PDF 预览'
          : action === 'print'
            ? `已提交双面交错套印（${modeLabel}）至 ${data?.printer_name}`
            : `已导出双面交错 PDF 至 ${res.path}`,
      );
    });
  }

  async function handleConfirmJob(jobId: string) {
    await runAction(async () => {
      const res = await api.confirmPrintJob(jobId);
      setData(res.print);
      onStateChange(res.state);
      onNotify('已标记本次套印为「教师确认完成」');
    });
  }

  async function handleSaveCalibration() {
    const nums = calShifts.map((s) => Number(s));
    if (nums.some((n) => Number.isNaN(n))) {
      setError('请输入有效的毫米数字（范围 -25 到 25）。');
      return;
    }
    await runAction(async () => {
      const res = await api.saveCalibration(calSide, nums as [number, number, number, number]);
      setData(res.print);
      onStateChange(res.state);
      setCalOpen(false);
      onNotify(`已保存${calSide === 1 ? '正面' : '背面'}套印校准参数`);
    });
  }

  async function handleStatReport(action: 'preview' | 'export' | 'print') {
    let path: string | null = null;
    if (action === 'export') {
      path = await pickSaveFile('导出全班讲评卷 PDF', '整份试题讲评卷.pdf', ['pdf']);
      if (!path) return;
    }
    await runAction(async () => {
      const res = await api.statReport({
        batch_id: batchId || null,
        action,
        path,
        answers: repAnswers,
        rates: repRates, choices:repChoices, attendance:repAttendance,
        summary: repSummary,
      });
      onNotify(action === 'preview' ? '已打开讲评卷预览' : action === 'print' ? '讲评卷已发送打印' : `已导出：${res.path}`);
    });
  }

  async function handleScorecard(action: 'preview' | 'export' | 'print') {
    if (!batchId) return;
    let path: string | null = null;
    if (action === 'export') {
      path = await pickSaveFile('导出班级成绩单 PDF', '班级成绩单.pdf', ['pdf']);
      if (!path) return;
    }
    await runAction(async () => {
      const res = await api.scorecard({ batch_id: batchId, action, path });
      onNotify(action === 'preview' ? '已打开成绩单预览' : action === 'print' ? '成绩单已发送打印' : `已导出：${res.path}`);
    });
  }

  async function handleExportCsv() {
    const path = await pickSaveFile('导出整份试题统计 CSV', '整份试题汇总.csv', ['csv']);
    if (!path) return;
    await runAction(async () => {
      const res = await api.exportStatsCsv(batchId || null, path);
      onNotify(`已导出统计 CSV：${res.path}`);
    });
  }

  async function handleArchiveLearning() {
    if (!batchId) return;
    await runAction(async () => {
      const res = await api.archiveLearning(batchId, archiveName, archiveDate);
      setArchiveOpen(false);
      onNotify(
        `已归档 ${res.saved_rows} 条做题记录到班级学情库${res.unbound ? `（跳过未配对 ${res.unbound} 份）` : ''}`,
      );
    });
  }

  const stats = data?.stats ?? null;
  const activeBatch = data?.batches.find((b) => b.id === batchId);

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-5 px-7 py-6">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <h1 className="text-xl font-bold text-slate-900">5 · 打印、导出与讲评</h1>
          {data && data.batches.length > 0 && (
            <select
              value={batchId}
              onChange={(e) => void load(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-800 outline-none focus:border-teal-500"
            >
              {data.batches.map((b) => (
                <option key={b.id} value={b.id}>
                  {b.name}{b.classroom ? ` · ${b.classroom.name}` : ''}
                </option>
              ))}
            </select>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={() => setCalOpen(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <SlidersHorizontal className="h-3.5 w-3.5 text-teal-600" />
            套印校准
          </button>
          <button
            type="button"
            onClick={onOpenEquipment}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
          >
            <Printer className="h-3.5 w-3.5 text-slate-500" />
            {data?.printer_ready ? `打印机：${data.printer_name}` : '配置本机打印机'}
          </button>
          <button
            type="button"
            onClick={onOpenLearning}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#0E232B] px-3.5 py-1.5 text-xs font-medium text-white hover:bg-[#163F45]"
          >
            <GraduationCap className="h-3.5 w-3.5" />
            班级与个人学情
          </button>
        </div>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">{error}</div>
      )}

      {/* Class Statistics Overview */}
      {stats && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
            <div className="text-xs text-slate-500">本批有效作业</div>
            <div className="mt-1 text-2xl font-bold text-slate-900">{stats.papers} 份</div>
            <div className="mt-0.5 text-[11px] text-slate-400">
              已完成复核 {stats.complete} 份{stats.pending ? ` · 待核对 ${stats.pending} 份` : ''}
            </div>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
            <div className="text-xs text-slate-500">全班平均分</div>
            <div className="mt-1 text-2xl font-bold text-teal-700">
              {stats.average !== null ? `${stats.average} 分` : '—'}
            </div>
            <div className="mt-0.5 text-[11px] text-slate-400">满分 {stats.items.length} 分</div>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
            <div className="text-xs text-slate-500">平均正确率</div>
            <div className="mt-1 text-2xl font-bold text-slate-900">
              {stats.mean_rate !== null ? `${(stats.mean_rate * 100).toFixed(1)}%` : '—'}
            </div>
            <div className="mt-0.5 text-[11px] text-slate-400">按已全部核对试卷计算</div>
          </div>
          <div className="rounded-2xl border border-slate-200 bg-white p-4 shadow-2xs">
            <div className="text-xs text-slate-500">当前输出纸型</div>
            <div className="mt-1 text-2xl font-bold font-mono text-slate-900">
              {data?.paper[0]}×{data?.paper[1]}
            </div>
            <div className="mt-0.5 text-[11px] text-slate-400">单位 mm · 实际大小 100%</div>
          </div>
        </div>
      )}

      {/* Main Cards Grid */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        {/* Card 1: Digital PDF Export */}
        <div className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div>
            <div className="flex items-center gap-2 text-base font-semibold text-slate-900">
              <FileText className="h-4 w-4 text-teal-600" />
              导出电子作业 PDF（带原卷）
            </div>
            <p className="mt-1 text-xs leading-relaxed text-slate-500">
              适合电脑查看、发给家长或白纸重印。请勿把带原卷 PDF 套印到学生原纸上。
            </p>
            <div className="mt-4">
              <label className="mb-1 block text-xs font-medium text-slate-600">
                纸张编号范围（留空导出整批，单份填 3，多份填 1,3-5）
              </label>
              <input
                type="text"
                value={numbers}
                onChange={(e) => setNumbers(e.target.value)}
                placeholder="留空导出全部有效试卷"
                className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm outline-none focus:border-teal-500"
              />
            </div>
          </div>
          <div className="mt-5 flex flex-wrap gap-2.5">
            <button
              type="button"
              disabled={busy || !batchId}
              onClick={() => void handleExportDigital(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0D9488] px-4 py-2 text-sm font-medium text-white hover:bg-[#0F766E] disabled:opacity-50"
            >
              <Download className="h-4 w-4" />
              导出原卷 + 红笔批注
            </button>
            <button
              type="button"
              disabled={busy || !batchId}
              onClick={() => void handleExportDigital(false)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
            >
              导出纯扫描原卷
            </button>
          </div>
        </div>

        {/* Card 2: Overlay Printing on Original Papers */}
        <div className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-base font-semibold text-slate-900">
                <Printer className="h-4 w-4 text-teal-600" />
                原纸套印（仅红色批注）
              </div>
              <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600">
                {activeBatch?.duplex ? '双面作业' : '单面作业'}
              </span>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              首次套印请先点右上角「套印校准」并在复印件上按实际大小 100% 试印一张。
            </p>

            {activeBatch?.duplex && (() => {
              const face1 = data?.faces.find((f) => f.side === 1);
              const face2 = data?.faces.find((f) => f.side === 2);
              const duplexReady = Boolean(face1?.ready && face2?.ready && face1.count === face2.count);
              return (
                <div className="mt-4 rounded-xl border border-teal-200 bg-teal-50/50 p-3.5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <span className="text-sm font-semibold text-teal-950">双面交错套印（正背交替）</span>
                      <span className="ml-2 text-xs text-teal-700">
                        {duplexReady
                          ? `${face1?.count} 份（共 ${(face1?.count ?? 0) * 2} 页，按正1→背1→正2→背2 交错）`
                          : '需正反两面均就绪且份数一致'}
                      </span>
                    </div>
                    <div className="flex items-center gap-3">
                      <select
                        value={duplexMode}
                        onChange={(e) => setDuplexMode(e.target.value as 'duplexlong' | 'duplexshort')}
                        className="rounded-md border border-teal-200 bg-white px-2 py-1 text-xs text-slate-700"
                      >
                        <option value="duplexlong">长边翻页</option>
                        <option value="duplexshort">短边翻页</option>
                      </select>
                      <label className="flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
                        <input
                          type="checkbox"
                          checked={duplexReverse}
                          onChange={(e) => setDuplexReverse(e.target.checked)}
                          className="accent-[#0D9488]"
                        />
                        逆序
                      </label>
                    </div>
                  </div>
                  <div className="mt-2.5 flex flex-wrap gap-2">
                    <button
                      type="button"
                      disabled={busy || !duplexReady}
                      onClick={() => void handleDuplexAction('preview')}
                      className="inline-flex items-center gap-1 rounded-lg border border-teal-200 bg-white px-2.5 py-1.5 text-xs font-medium text-teal-900 hover:bg-teal-50 disabled:opacity-40"
                    >
                      <Eye className="h-3.5 w-3.5" />
                      预览双面交错 PDF
                    </button>
                    <button
                      type="button"
                      disabled={busy || !duplexReady}
                      onClick={() => void handleDuplexAction('export')}
                      className="inline-flex items-center gap-1 rounded-lg border border-teal-200 bg-white px-2.5 py-1.5 text-xs font-medium text-teal-900 hover:bg-teal-50 disabled:opacity-40"
                    >
                      <Download className="h-3.5 w-3.5" />
                      导出双面 PDF
                    </button>
                    <button
                      type="button"
                      disabled={busy || !duplexReady}
                      onClick={() => void handleDuplexAction('print')}
                      className="inline-flex items-center gap-1 rounded-lg bg-[#0D9488] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#0F766E] disabled:opacity-40"
                    >
                      <Printer className="h-3.5 w-3.5" />
                      直接双面套印
                    </button>
                  </div>
                </div>
              );
            })()}

            <div className="mt-4 space-y-3">
              {!data?.faces.length ? (
                <div className="rounded-xl border border-dashed border-slate-200 py-6 text-center text-xs text-slate-400">
                  暂无可输出的批次面
                </div>
              ) : (
                data.faces.map((face) => (
                  <div
                    key={face.side}
                    className="rounded-xl border border-slate-200 bg-slate-50/70 p-3.5"
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <span className="text-sm font-semibold text-slate-900">{face.label}（单面）</span>
                        <span className="ml-2 text-xs text-slate-500">
                          {face.ready ? `${face.count} 张已就绪` : face.reason || '需先完成核对'}
                        </span>
                      </div>
                      <label className="flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
                        <input
                          type="checkbox"
                          checked={Boolean(reverseFace[face.side])}
                          onChange={(e) =>
                            setReverseFace((prev) => ({ ...prev, [face.side]: e.target.checked }))
                          }
                          className="accent-[#0D9488]"
                        />
                        逆序输出
                      </label>
                    </div>
                    <div className="mt-2.5 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy || !face.ready}
                        onClick={() => void handleFaceAction(face.side, 'preview')}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                      >
                        <Eye className="h-3.5 w-3.5" />
                        预览仅批注 PDF
                      </button>
                      <button
                        type="button"
                        disabled={busy || !face.ready}
                        onClick={() => void handleFaceAction(face.side, 'export')}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
                      >
                        <Download className="h-3.5 w-3.5" />
                        导出 PDF + 清单
                      </button>
                      <button
                        type="button"
                        disabled={busy || !face.ready}
                        onClick={() => void handleFaceAction(face.side, 'print')}
                        className="inline-flex items-center gap-1 rounded-lg bg-[#0E232B] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#163F45] disabled:opacity-40"
                      >
                        <Printer className="h-3.5 w-3.5" />
                        单面套印
                      </button>
                    </div>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Card 3: Class Report, Scorecard & Learning Archive */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div className="flex items-center gap-2 text-base font-semibold text-slate-900">
            <Award className="h-4 w-4 text-teal-600" />
            全班讲评卷、成绩单与统计表
          </div>
          <div className="mt-3 flex flex-wrap gap-4 text-xs text-slate-700">
            <label className="flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={repAnswers} onChange={(e) => setRepAnswers(e.target.checked)} className="accent-[#0D9488]" />
              印参考答案
            </label>
            <label className="flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={repRates} onChange={(e) => setRepRates(e.target.checked)} className="accent-[#0D9488]" />
              印逐题正确率
            </label>
            <label className="flex items-center gap-1.5">
              <input type="checkbox" checked={repChoices} onChange={e=>setRepChoices(e.target.checked)} className="accent-teal-600"/>在每个选项前印选择人数
            </label>
            <label className="flex items-center gap-1.5">
              <input type="checkbox" checked={repAttendance} onChange={e=>setRepAttendance(e.target.checked)} className="accent-teal-600"/>印未交名单
            </label>
            <label className="flex cursor-pointer items-center gap-1.5">
              <input type="checkbox" checked={repSummary} onChange={(e) => setRepSummary(e.target.checked)} className="accent-[#0D9488]" />
              角落印总分汇总
            </label>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleStatReport('preview')}
              className="inline-flex items-center gap-1 rounded-lg bg-[#0E232B] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#163F45]"
            >
              <Eye className="h-3.5 w-3.5" />
              预览讲评卷
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleStatReport('export')}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              导出讲评卷 PDF
            </button>
            <button
              type="button"
              disabled={busy || !activeBatch?.classroom}
              onClick={() => void handleScorecard('preview')}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
            >
              预览成绩单
            </button>
            <button
              type="button"
              disabled={busy || !activeBatch?.classroom}
              onClick={() => void handleScorecard('export')}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-40"
            >
              导出成绩单 PDF
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleExportCsv()}
              className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              <FileSpreadsheet className="h-3.5 w-3.5 text-teal-600" />
              导出统计 CSV
            </button>
          </div>
        </div>

        {/* Archive & Print Job History */}
        <div className="flex flex-col justify-between rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div>
            <div className="flex items-center justify-between">
              <div className="flex items-center gap-2 text-base font-semibold text-slate-900">
                <Archive className="h-4 w-4 text-teal-600" />
                学情归档与套印记录
              </div>
              <button
                type="button"
                disabled={busy || !activeBatch?.classroom}
                onClick={() => setArchiveOpen(true)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-[#0D9488] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#0F766E] disabled:opacity-40"
              >
                <Archive className="h-3.5 w-3.5" />
                归档到班级学情库
              </button>
            </div>
            <p className="mt-1 text-xs text-slate-500">
              {activeBatch?.classroom
                ? `当前关联班级：${activeBatch.classroom.name}。核对名单与疑点后可一键归档，用于纵向追踪错因。`
                : '本批次尚未关联班级，请先在第 3 步关联班级后再归档或生成成绩单。'}
            </p>

            {data && data.jobs.length > 0 && (
              <div className="mt-3 max-h-36 space-y-1.5 overflow-y-auto">
                {data.jobs.map((job) => (
                  <div
                    key={job.id}
                    className="flex items-center justify-between rounded-lg border border-slate-100 bg-slate-50 px-3 py-2 text-xs"
                  >
                    <div className="min-w-0 pr-2">
                      <span className="font-medium text-slate-800">
                        {job.side === 0 ? '双面交错' : job.side === 1 ? '正面' : '背面'}
                      </span>
                      <span className={`ml-2 ${job.stale ? 'text-amber-700' : 'text-slate-500'}`}>
                        {job.stale ? (job.stale_reason || '需重新打印') : job.status}
                      </span>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => void api.openPath(job.path).catch(() => undefined)}
                        className="rounded p-1 text-slate-400 hover:bg-white hover:text-slate-700"
                        title="打开文件"
                      >
                        <ExternalLink className="h-3.5 w-3.5" />
                      </button>
                      {job.stale ? (
                        <span className="rounded bg-amber-100 px-1.5 py-0.5 text-[10px] font-medium text-amber-800">
                          历史记录
                        </span>
                      ) : job.status !== '教师确认完成' ? (
                        <button
                          type="button"
                          onClick={() => void handleConfirmJob(job.id)}
                          className="rounded-md bg-emerald-600 px-2 py-0.5 text-[11px] font-medium text-white hover:bg-emerald-700"
                        >
                          确认完成
                        </button>
                      ) : (
                        <CheckCircle2 className="h-4 w-4 text-emerald-600" />
                      )}
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Per-Question Correct Rate Table */}
      {stats && stats.items.length > 0 && (
        <div className="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xs">
          <div className="border-b border-slate-100 px-5 py-3 text-sm font-semibold text-slate-900">
            逐题正确率分布（共 {stats.items.length} 题）
          </div>
          <div className="max-h-72 overflow-y-auto">
            <table className="w-full border-collapse text-xs">
              <thead className="sticky top-0 bg-slate-50 text-left text-slate-500">
                <tr>
                  <th className="border-b border-slate-200 px-4 py-2">题号</th>
                  <th className="border-b border-slate-200 px-3 py-2">题型</th>
                  <th className="border-b border-slate-200 px-3 py-2 text-right">对 / 半对 / 错</th>
                  <th className="border-b border-slate-200 px-4 py-2">正确率</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {stats.items.map((it) => {
                  const pct = it.rate !== null ? Math.round(it.rate * 100) : null;
                  return (
                    <tr key={it.id} className="hover:bg-slate-50/70">
                      <td className="px-4 py-2 font-medium text-slate-800">{it.label}</td>
                      <td className="px-3 py-2 text-slate-500">{it.type || '—'}</td>
                      <td className="px-3 py-2 text-right font-mono">
                        <span className="text-emerald-700">{it.correct}</span> /{' '}
                        <span className="text-amber-700">{it.partial}</span> /{' '}
                        <span className="text-red-600">{it.wrong}</span>
                      </td>
                      <td className="w-56 px-4 py-2">
                        {pct !== null ? (
                          <div className="flex items-center gap-2">
                            <div className="h-2 flex-1 overflow-hidden rounded-full bg-slate-100">
                              <div
                                className={`h-full rounded-full ${
                                  pct >= 80 ? 'bg-emerald-500' : pct >= 60 ? 'bg-amber-500' : 'bg-red-500'
                                }`}
                                style={{ width: `${pct}%` }}
                              />
                            </div>
                            <span className="w-10 text-right font-mono font-semibold text-slate-700">{pct}%</span>
                          </div>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Calibration Modal */}
      <Modal
        open={calOpen}
        title="打印测试纸与套印校准"
        subtitle={
          data
            ? `纸型 ${data.paper[0]} × ${data.paper[1]} mm · 十字中心距左边 ${data.paper[0] / 2} mm，距顶/底边 ${data.inset_mm} mm`
            : undefined
        }
        onClose={() => setCalOpen(false)}
        footer={
          <>
            <button
              type="button"
              onClick={() => setCalOpen(false)}
              className="rounded-lg border border-slate-300 bg-white px-4 py-1.5 text-sm font-medium text-slate-700"
            >
              取消
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSaveCalibration()}
              className="rounded-lg bg-[#0D9488] px-4 py-1.5 text-sm font-medium text-white hover:bg-[#0F766E]"
            >
              保存校准补偿
            </button>
          </>
        }
      >
        <div className="space-y-4 text-sm">
          <p className="text-xs leading-relaxed text-slate-600">
            先按 100% 实际大小打印测试纸，量取十字中心偏差（实测减目标）：偏右/偏下填正数，偏左/偏上填负数，单位 mm。
          </p>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void runAction(async () => { await api.calibrationProbe(false); onNotify('已打开测试纸 PDF'); })}
              className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
            >
              预览两张测试纸 PDF
            </button>
            <button
              type="button"
              disabled={busy || !data?.printer_ready}
              onClick={() => void runAction(async () => { await api.calibrationProbe(true); onNotify('测试纸已提交打印'); })}
              className="rounded-lg bg-[#0E232B] px-3 py-1.5 text-xs font-medium text-white hover:bg-[#163F45] disabled:opacity-40"
            >
              直接打印测试纸
            </button>
          </div>

          <div className="flex gap-2">
            {[1, 2].map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => setCalSide(s)}
                className={`rounded-lg px-3 py-1.5 text-xs font-medium ${
                  calSide === s ? 'bg-[#0D9488] text-white' : 'bg-slate-100 text-slate-600'
                }`}
              >
                {s === 1 ? '正面校准' : '背面单独校准'}
              </button>
            ))}
          </div>

          <div className="grid grid-cols-2 gap-3">
            {(['上方 X (mm)', '上方 Y (mm)', '下方 X (mm)', '下方 Y (mm)'] as const).map((label, idx) => (
              <div key={label}>
                <label className="mb-1 block text-xs font-medium text-slate-600">{label}</label>
                <input
                  type="number"
                  step="0.5"
                  value={calShifts[idx]}
                  onChange={(e) =>
                    setCalShifts((prev) => {
                      const next = [...prev] as [string, string, string, string];
                      next[idx] = e.target.value;
                      return next;
                    })
                  }
                  className="w-full rounded-lg border border-slate-200 px-3 py-1.5 font-mono text-sm outline-none focus:border-teal-500"
                />
              </div>
            ))}
          </div>
        </div>
      </Modal>

      {/* Archive to Learning Modal */}
      <Modal
        open={archiveOpen}
        title="归档到班级学情库"
        subtitle="仅写入已审核且已配对学生的做题记录，支持重复归档自动更新本批次。"
        widthClass="max-w-md"
        onClose={() => setArchiveOpen(false)}
        footer={
          <>
            <button
              type="button"
              onClick={() => setArchiveOpen(false)}
              className="rounded-lg border border-slate-300 bg-white px-4 py-1.5 text-sm font-medium text-slate-700"
            >
              取消
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleArchiveLearning()}
              className="rounded-lg bg-[#0D9488] px-4 py-1.5 text-sm font-medium text-white hover:bg-[#0F766E]"
            >
              确认归档
            </button>
          </>
        }
      >
        <div className="space-y-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">作业名称</label>
            <input
              type="text"
              value={archiveName}
              onChange={(e) => setArchiveName(e.target.value)}
              className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm outline-none focus:border-teal-500"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-slate-600">作业日期（YYYY-MM-DD）</label>
            <input
              type="date"
              value={archiveDate}
              onChange={(e) => setArchiveDate(e.target.value)}
              className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm outline-none focus:border-teal-500"
            />
          </div>
        </div>
      </Modal>
    </div>
  );
}
