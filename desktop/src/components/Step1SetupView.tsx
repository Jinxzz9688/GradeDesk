import { useCallback, useEffect, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  FileImage,
  FilePlus2,
  FolderInput,
  Loader2,
  RotateCw,
  Sparkles,
  Square,
  Trash2,
  Upload,
} from 'lucide-react';
import { api, mediaUrl, pickOpenFile, pickOpenFiles, pickSaveFile, subscribeTask } from '../api';
import type { BackendConfig, SetupState, SubjectPack, SystemInfo, TaskSnapshot, WorkspaceState } from '../types';

interface Step1SetupViewProps {
  backend: BackendConfig;
  info: SystemInfo;
  state: WorkspaceState;
  onStateChange: (next: WorkspaceState) => void;
  onNotify: (msg: string) => void;
  onOpenModels: () => void;
  onGoStep: (stepIndex: number) => void;
}

function packTitle(pack: SubjectPack): string {
  return `${pack.name} v${pack.version}`;
}

export function Step1SetupView({
  backend,
  info,
  state,
  onStateChange,
  onNotify,
  onOpenModels,
  onGoStep,
}: Step1SetupViewProps) {
  const [setup, setSetup] = useState<SetupState | null>(null);
  const [instructions, setInstructions] = useState('');
  const [teacherAnswers, setTeacherAnswers] = useState(false);
  const [activeTab, setActiveTab] = useState<'blank' | 'context'>('blank');
  const [selectedIndex, setSelectedIndex] = useState(0);
  const [imgVersion, setImgVersion] = useState(() => Date.now());
  const mediaVer = `${state.project.id}:${state.project.revision}:${imgVersion}`;
  const [pasted, setPasted] = useState('');
  const [busy, setBusy] = useState(false);
  const [task, setTask] = useState<TaskSnapshot | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const data = await api.getSetupState();
      setSetup(data);
      setInstructions(data.instructions);
      setTeacherAnswers(data.teacher_answers);
    } catch (e) {
      setError((e as Error).message);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load, state.project.id, state.project.revision]);

  async function handleImport(
    kind: 'blank' | 'context',
    opts?: { demo?: boolean; scan?: boolean; duplex?: boolean; teacher?: boolean; answerKey?: boolean },
  ) {
    const title =
      kind === 'blank'
        ? opts?.teacher
          ? '选择教师手写答案卷（PDF 或图片）'
          : '选择空白试卷（PDF 或图片）'
        : opts?.answerKey
          ? opts?.demo
            ? '选择教师示范卡（PDF 或图片）'
            : '选择电子参考答案（PDF 或图片）'
          : '选择补充资料（PDF 或图片）';
    const paths = opts?.scan ? [] : await pickOpenFiles(title, ['pdf', 'png', 'jpg', 'jpeg']);
    if (!opts?.scan && paths.length === 0) return;
    if (kind === 'blank' && (setup?.has_questions || setup?.has_submissions)) {
      if (!window.confirm('替换试卷将清空当前题目与批改记录，确定继续吗？')) return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await api.importSetupFiles({
        kind,
        paths,
        scan: opts?.scan,
        duplex: opts?.duplex,
        physical: opts?.scan,
        teacher_reference: Boolean(opts?.teacher),
        teacher_demo: opts?.demo,
        answer_key: Boolean(opts?.answerKey),
      });
      setSetup(res.setup);
      setTeacherAnswers(res.setup.teacher_answers);
      onStateChange(res.state);
      setActiveTab(kind);
      setSelectedIndex(0);
      setImgVersion((v) => v + 1);
      onNotify(
        opts?.demo
          ? '已添加教师示范卡，请点击「识别示范卡答案」'
          : kind === 'blank'
            ? `已导入 ${res.setup.blank.length} 页试卷`
            : `已添加补充资料，共 ${res.setup.context.length} 页`,
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleRotate(kind: 'blank' | 'context', index: number) {
    setBusy(true);
    setError(null);
    try {
      const res = await api.rotateSetupPage(kind, index);
      setSetup(res.setup);
      onStateChange(res.state);
      setImgVersion((v) => v + 1);
      onNotify('已旋转 180°');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete(kind: 'blank' | 'context', index: number) {
    setBusy(true);
    setError(null);
    try {
      const res = await api.deleteSetupPage(kind, index);
      setSetup(res.setup);
      onStateChange(res.state);
      setSelectedIndex((prev) =>
        Math.max(0, Math.min(prev, (kind === 'blank' ? res.setup.blank.length : res.setup.context.length) - 1)),
      );
      setImgVersion((v) => v + 1);
      onNotify('已移除该页');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveOptions(next?: {
    card_mode?: boolean;
    pasted?: string;
    teacher_answers?: boolean;
    instructions?: string;
    paper?: [number, number];
    subject_key?: string;
  }) {
    setError(null);
    try {
      const res = await api.updateSetupOptions({
        teacher_answers: next?.card_mode ? false : (next?.teacher_answers ?? teacherAnswers),
        instructions: next?.instructions ?? instructions,
        paper: next?.paper,
        card_mode: next?.card_mode,
        pasted: next?.pasted,
        subject_key: next?.subject_key,
      });
      setSetup(res.setup);
      onStateChange(res.state);
      if (next?.card_mode) setTeacherAnswers(false);
      if (next?.pasted) onGoStep(1);
      if (next?.subject_key !== undefined) {
        onNotify(res.setup.subject_pack ? `已切换学科规则：${packTitle(res.setup.subject_pack)}` : '已关闭附加学科规则');
      }
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function handleImportSubjectPack() {
    const path = await pickOpenFile('选择学科规则包（.gradedesk-subject.json）', ['json']);
    if (!path) return;
    setBusy(true);
    setError(null);
    try {
      const res = await api.importSubjectPack(path);
      setSetup(res.setup);
      onStateChange(res.state);
      onNotify(`已导入并启用学科规则包：${packTitle(res.imported)}`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleAnalyze() {
    if (!setup || setup.blank.length === 0) {
      setError('请先导入空白试卷或教师手写答案卷。');
      return;
    }
    if (!state.model_configured) {
      onOpenModels();
      return;
    }
    setError(null);
    try {
      const started = await api.startAnalyze({ instructions, teacher_answers: teacherAnswers });
      setTask(started);
      const finalSnap = await subscribeTask<{ question_count?: number }>(started.id, (snap) => setTask(snap));
      if (finalSnap.status === 'done') {
        const fresh = await api.projectState();
        onStateChange(fresh);
        await load();
        onNotify(`识别完成，共提取 ${finalSnap.result?.question_count ?? fresh.project.counts.questions} 道题`);
        onGoStep(1);
      } else if (finalSnap.status === 'error') {
        setError(finalSnap.error || '试题识别失败');
      } else if (finalSnap.status === 'cancelled') {
        onNotify('已取消识别任务');
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setTask(null);
    }
  }

  const pages = setup ? (activeTab === 'blank' ? setup.blank : setup.context) : [];
  const current = pages[selectedIndex] ?? null;
  const paperMatched = setup
    ? Object.entries(info.papers).find(([, dims]) => dims[0] === setup.paper[0] && dims[1] === setup.paper[1])?.[0]
    : undefined;
  const activeSubjectKey = setup?.subject_pack ? packTitle(setup.subject_pack) : '__none__';
  const subjectLocked = Boolean(setup?.has_questions || setup?.has_submissions);

  return (
    <div className="mx-auto flex h-full w-full max-w-6xl flex-col gap-5 px-7 py-6">
      {/* Top Action Bar */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-[22px] font-bold tracking-tight text-[#1D1D1F]">1 · 导入试题与参考答案</h1>
          <p className="mt-1 text-[13.5px] text-[rgba(60,60,67,0.75)]">
            {setup?.card_mode
              ? '先准备一份未填写的空白卡和一份答案。学生卡留到第 3 步再导入。'
              : '导入空白卷或教师已手写答案的试卷（支持多页），再由 AI 提取题号、参考答案与书写框。'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          {/* Apple Segmented Control */}
          <div className="apple-segmented" role="group" aria-label="作业类型">
            {(['普通练习', '答题卡'] as const).map((label, i) => {
              const selected = Boolean(setup?.card_mode) === Boolean(i);
              return (
                <button
                  key={label}
                  type="button"
                  disabled={busy || Boolean(task) || !setup}
                  data-active={selected}
                  aria-pressed={selected}
                  className="apple-segmented-item disabled:opacity-45"
                  onClick={() => void handleSaveOptions({ card_mode: Boolean(i) })}
                >
                  {label}
                </button>
              );
            })}
          </div>

          <button
            type="button"
            onClick={onOpenModels}
            title="点击切换拆题模型或配置路由"
            className="apple-btn-secondary inline-flex items-center gap-1.5 px-3 py-2 text-xs"
          >
            <span className="text-[rgba(60,60,67,0.68)]">拆题模型：</span>
            <span className="max-w-[210px] truncate font-semibold text-[#1D1D1F]">
              {state.model_configured ? state.route_summary?.analyze_label || '已就绪' : '未配置（点击设置）'}
            </span>
          </button>

          {state.project.counts.questions > 0 && (
            <button
              type="button"
              onClick={() => onGoStep(1)}
              className="apple-btn-secondary inline-flex items-center gap-1.5 px-3.5 py-2 text-[13px]"
            >
              前往第 2 步核对答案
              <ArrowRight className="h-4 w-4" />
            </button>
          )}

          <button
            type="button"
            disabled={
              busy ||
              Boolean(task) ||
              !setup?.blank.length ||
              (Boolean(setup?.card_mode) && !setup.context.some((p) => p.answer_key))
            }
            onClick={() => void handleAnalyze()}
            className="apple-btn-prominent inline-flex items-center gap-2 px-4 py-2 text-[13.5px] disabled:opacity-45"
          >
            {task ? <Loader2 className="h-4 w-4 animate-spin" /> : <Sparkles className="h-4 w-4" />}
            {task
              ? '正在识别…'
              : setup?.card_mode
                ? setup.context.some((p) => p.teacher_demo)
                  ? '识别示范卡答案'
                  : '识别参考答案'
                : 'AI 识别题目与答案'}
          </button>
        </div>
      </div>

      {/* Live SSE Progress */}
      {task && (
        <div className="flex items-center justify-between gap-4 rounded-[16px] border border-[#B8D9FF] bg-[#EEF6FF] px-4 py-3 text-sm text-[#003D82]">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2 font-medium">
              <Loader2 className="h-4 w-4 animate-spin text-[#0071EC]" />
              <span className="truncate">{task.message}</span>
            </div>
            <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[#B8D9FF]/60">
              <div
                className="h-full rounded-full bg-[#0071EC] transition-all duration-300"
                style={{ width: `${Math.round((task.progress ?? 0.25) * 100)}%` }}
              />
            </div>
          </div>
          <button
            type="button"
            onClick={() => void api.cancelTask(task.id)}
            className="apple-btn-secondary inline-flex shrink-0 items-center gap-1 px-3 py-1.5 text-xs"
          >
            <Square className="h-3 w-3" />
            取消
          </button>
        </div>
      )}

      {error && (
        <div className="rounded-[14px] border border-[#F5B7B1] bg-[#FFECEB] px-4 py-3 text-[13.5px] text-[#C41E14]">
          {error}
        </div>
      )}

      {/* Main 2-column Layout */}
      <div className="grid min-h-0 flex-1 grid-cols-12 gap-5">
        {/* Left Controls */}
        <div className="col-span-5 flex flex-col gap-4 overflow-y-auto pr-1">
          <div className="apple-card p-5">
            {setup?.card_mode ? (
              <div className="space-y-4 text-sm text-[#1D1D1F] [&_button]:rounded-[10px] [&_button]:border [&_button]:border-[#B8D9FF] [&_button]:bg-[#F5F9FF] [&_button]:px-3 [&_button]:py-2 [&_button]:font-medium [&_button]:text-[#0062CE] [&_button:disabled]:opacity-40">
                <fieldset disabled={busy || Boolean(task)} className="space-y-2">
                  <legend className="font-semibold">① 准备空白卡 · {setup.blank.length} 页</legend>
                  <p className="text-xs leading-5 text-[rgba(60,60,67,0.75)]">
                    只放一份未作答的卡，用来定位题框。双面请按正、背顺序。重新导入会替换原模板和答案。
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <button onClick={() => void handleImport('blank')}>导入空白卡 PDF / 图片</button>
                    {[false, true].map((duplex) => (
                      <button key={String(duplex)} onClick={() => void handleImport('blank', { scan: true, duplex })}>
                        {duplex ? '双面' : '单面'}扫描
                      </button>
                    ))}
                  </div>
                </fieldset>
                <fieldset
                  disabled={!setup.blank.length || busy || Boolean(task)}
                  className="space-y-2 border-t border-black/[0.07] pt-3"
                >
                  <legend className="font-semibold">② 提供答案 · 三选一</legend>
                  <p className="text-xs leading-5 text-[rgba(60,60,67,0.75)]">
                    同版教师示范卡需已填好答案，页序与空白卡一致。也可直接提供电子答案。新文件会替换上一份答案文件。
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <button onClick={() => void handleImport('context', { answerKey: true, demo: true })}>
                      导入教师示范卡
                    </button>
                    <button
                      onClick={() =>
                        void handleImport('context', {
                          answerKey: true,
                          demo: true,
                          scan: true,
                          duplex: setup.blank.length === 2,
                        })
                      }
                    >
                      扫描教师示范卡
                    </button>
                    <button onClick={() => void handleImport('context', { answerKey: true })}>
                      导入电子答案 PDF / 图片
                    </button>
                  </div>
                  {setup.context.some((p) => p.answer_key) && (
                    <p className="rounded-[10px] bg-[#EEF6FF] p-2.5 text-xs font-medium text-[#004FA8]">
                      已添加{setup.context.some((p) => p.teacher_demo) ? '教师示范卡' : '电子答案'}，请点击右上角识别答案。
                    </p>
                  )}
                  <textarea
                    value={pasted}
                    onChange={(e) => setPasted(e.target.value)}
                    placeholder="或直接粘贴答案，例如 1-5 ECABD"
                    className="w-full rounded-[10px] border border-black/[0.12] bg-[#F5F5F7] p-2.5 text-sm outline-none focus:border-[#007AFF] focus:bg-white"
                  />
                  <button
                    disabled={!setup.has_questions || !pasted.trim()}
                    onClick={() => void handleSaveOptions({ pasted })}
                  >
                    填入答案并核对
                  </button>
                </fieldset>
                {busy && (
                  <button onClick={() => void api.stopScan().catch((e) => setError(e.message))}>停止扫描</button>
                )}
                <h2 className="font-semibold">③ 确认后再导入学生卡</h2>
                <p className="text-xs leading-5 text-[rgba(60,60,67,0.75)]">
                  到第 2 步检查答案、确认全部题框。再到第 3 步按顺序扫描或导入整班学生卡，先试批一份。
                </p>
                <button
                  disabled={busy || !setup.has_questions}
                  onClick={async () => {
                    try {
                      const path = await pickSaveFile('保存已确认的模板', '答题卡模板.gradedesk.json', ['json']);
                      if (path) {
                        await api.saveCardTemplate(path);
                        onNotify('答题卡模板已保存');
                      }
                    } catch (e) {
                      setError((e as Error).message);
                    }
                  }}
                >
                  保存已确认模板
                </button>
              </div>
            ) : (
              <>
                <h2 className="text-[14px] font-semibold text-[#1D1D1F]">导入试题模板</h2>
                <div className="mt-3 flex flex-wrap gap-2 text-xs">
                  {[false, true].map((duplex) => (
                    <button
                      key={String(duplex)}
                      type="button"
                      disabled={busy || Boolean(task)}
                      onClick={() => void handleImport('blank', { scan: true, duplex, teacher: teacherAnswers })}
                      className="apple-btn-tinted px-3 py-1.5 disabled:opacity-45"
                    >
                      {duplex ? '双面' : '单面'}扫描{teacherAnswers ? '教师卷' : '空白卷'}
                    </button>
                  ))}
                  {busy && (
                    <button
                      type="button"
                      className="apple-btn-secondary px-3 py-1.5"
                      onClick={() => void api.stopScan().catch((e) => setError(e.message))}
                    >
                      停止扫描
                    </button>
                  )}
                </div>
                <p className="mt-1.5 text-xs text-[rgba(60,60,67,0.75)]">
                  支持 PDF、JPG、PNG。双面试题请按正面、背面顺序导入（共 2 页）。
                </p>
                <div className="mt-4 grid grid-cols-2 gap-2.5">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleImport('blank', { teacher: false })}
                    className="flex flex-col items-center gap-1.5 rounded-[14px] border border-black/[0.08] bg-[#F5F5F7]/75 px-3 py-4 text-center transition hover:border-[#0071EC]/45 hover:bg-[#EEF6FF]/60 disabled:opacity-50"
                  >
                    <Upload className="h-5 w-5 text-[#0071EC]" />
                    <span className="text-[13.5px] font-semibold text-[#1D1D1F]">导入空白试卷</span>
                    <span className="text-[11px] text-[rgba(60,60,67,0.75)]">PDF 或照片</span>
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleImport('blank', { teacher: true })}
                    className="flex flex-col items-center gap-1.5 rounded-[14px] border border-black/[0.08] bg-[#F5F5F7]/75 px-3 py-4 text-center transition hover:border-[#0071EC]/45 hover:bg-[#EEF6FF]/60 disabled:opacity-50"
                  >
                    <FilePlus2 className="h-5 w-5 text-[#C96A00]" />
                    <span className="text-[13.5px] font-semibold text-[#1D1D1F]">教师手写答案卷</span>
                    <span className="text-[11px] text-[rgba(60,60,67,0.75)]">提取红笔/手写答案</span>
                  </button>
                </div>

                <div className="mt-4 flex flex-wrap gap-2 border-t border-black/[0.07] pt-3.5">
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleImport('context', { answerKey: true })}
                    className="apple-btn-secondary px-3 py-1.5 text-xs"
                  >
                    + 添加电子参考答案
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleImport('context', { answerKey: false })}
                    className="apple-btn-secondary px-3 py-1.5 text-xs"
                  >
                    + 添加补充资料 / 课文阅读
                  </button>
                </div>
              </>
            )}
          </div>

          <div className="apple-card space-y-4 p-5">
            <h2 className="text-[14px] font-semibold text-[#1D1D1F]">学科规则与试题参数</h2>

            {/* Subject Rule Pack Picker */}
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <label className="flex items-center gap-1.5 text-xs font-medium text-[rgba(60,60,67,0.75)]">
                  <BookOpen className="h-3.5 w-3.5 text-[#0071EC]" />
                  学科批改规则包
                </label>
                <button
                  type="button"
                  disabled={busy || Boolean(task) || subjectLocked}
                  onClick={() => void handleImportSubjectPack()}
                  title={subjectLocked ? '已有题目或批改结果时已锁定学科规则，新建作业可切换' : '导入本地 .gradedesk-subject.json 学科规则包'}
                  className="inline-flex items-center gap-1 text-xs font-medium text-[#0062CE] hover:underline disabled:opacity-40"
                >
                  <FolderInput className="h-3 w-3" />
                  导入规则包…
                </button>
              </div>
              <select
                value={activeSubjectKey}
                disabled={busy || Boolean(task) || subjectLocked}
                onChange={(e) => void handleSaveOptions({ subject_key: e.target.value })}
                className="w-full rounded-[10px] border border-black/[0.12] bg-[#F5F5F7] px-3 py-2 text-[13.5px] font-medium text-[#1D1D1F] outline-none transition focus:border-[#007AFF] focus:bg-white disabled:opacity-60"
              >
                {(setup?.subject_packs ?? []).map((pack) => {
                  const key = packTitle(pack);
                  return (
                    <option key={key} value={key}>
                      {key}
                    </option>
                  );
                })}
                <option value="__none__">不附加学科规则（仅按通用题干判分）</option>
              </select>
              {setup?.subject_pack?.rule && (
                <details className="mt-2 rounded-[10px] bg-[#F5F5F7] px-3 py-2 text-xs text-[rgba(60,60,67,0.82)]">
                  <summary className="cursor-pointer font-medium text-[#1D1D1F] select-none">
                    已启用「{setup.subject_pack.name}」规则要点（点击展开）
                  </summary>
                  <p className="mt-1.5 whitespace-pre-line leading-relaxed">{setup.subject_pack.rule}</p>
                </details>
              )}
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-medium text-[rgba(60,60,67,0.75)]">当前作业纸型</label>
              <select
                value={paperMatched ?? ''}
                onChange={(e) => {
                  const dims = info.papers[e.target.value];
                  if (dims) void handleSaveOptions({ paper: dims });
                }}
                className="w-full rounded-[10px] border border-black/[0.12] bg-[#F5F5F7] px-3 py-2 text-[13.5px] text-[#1D1D1F] outline-none transition focus:border-[#007AFF] focus:bg-white"
              >
                {!paperMatched && setup && (
                  <option value="">
                    自定义：{setup.paper[0]} × {setup.paper[1]} mm
                  </option>
                )}
                {Object.keys(info.papers).map((label) => (
                  <option key={label} value={label}>
                    {label}
                  </option>
                ))}
              </select>
            </div>

            {!setup?.card_mode && (
              <label className="flex cursor-pointer items-center gap-2.5 text-[13.5px] text-[#1D1D1F]">
                <input
                  type="checkbox"
                  checked={teacherAnswers}
                  onChange={(e) => {
                    setTeacherAnswers(e.target.checked);
                    void handleSaveOptions({ teacher_answers: e.target.checked });
                  }}
                  className="h-4 w-4 accent-[#0071EC]"
                />
                试卷已由教师手写答案（要求模型忠实提取）
              </label>
            )}

            <div>
              <label className="mb-1.5 block text-xs font-medium text-[rgba(60,60,67,0.75)]">
                补充评分要求（发送给识别模型）
              </label>
              <textarea
                rows={3}
                value={instructions}
                onChange={(e) => setInstructions(e.target.value)}
                onBlur={() => void handleSaveOptions({ instructions })}
                placeholder="例如：字词默写严判错别字；第 7、8 题开放表达符合题干要求即可得分…"
                className="w-full rounded-[10px] border border-black/[0.12] bg-[#F5F5F7] px-3 py-2 text-[13.5px] text-[#1D1D1F] outline-none transition focus:border-[#007AFF] focus:bg-white"
              />
            </div>
          </div>
        </div>

        {/* Right Page Gallery & Preview */}
        <div className="apple-card col-span-7 flex min-h-0 flex-col overflow-hidden">
          <div className="flex items-center justify-between border-b border-black/[0.07] px-4 py-3">
            <div className="apple-segmented" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'blank'}
                data-active={activeTab === 'blank'}
                onClick={() => {
                  setActiveTab('blank');
                  setSelectedIndex(0);
                }}
                className="apple-segmented-item"
              >
                试题模板（{setup?.blank.length ?? 0}）
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={activeTab === 'context'}
                data-active={activeTab === 'context'}
                onClick={() => {
                  setActiveTab('context');
                  setSelectedIndex(0);
                }}
                className="apple-segmented-item"
              >
                补充资料与答案（{setup?.context.length ?? 0}）
              </button>
            </div>

            {current && (
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleRotate(activeTab, current.index)}
                  className="apple-btn-secondary inline-flex items-center gap-1 px-2.5 py-1 text-xs"
                >
                  <RotateCw className="h-3.5 w-3.5" />
                  旋转 180°
                </button>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleDelete(activeTab, current.index)}
                  className="inline-flex items-center gap-1 rounded-[10px] border border-[#F5B7B1] bg-white px-2.5 py-1 text-xs font-medium text-[#C41E14] transition hover:bg-[#FFECEB]"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  移除
                </button>
              </div>
            )}
          </div>

          {pages.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2 p-8 text-[rgba(60,60,67,0.68)]">
              <FileImage className="h-10 w-10 text-black/[0.18]" />
              <p className="text-[14px] font-medium text-[#1D1D1F]">
                尚未导入{activeTab === 'blank' ? '试题模板' : '补充资料'}
              </p>
              <p className="text-xs">点击左侧面板导入 PDF 或高清试卷照片</p>
            </div>
          ) : (
            <div className="flex min-h-0 flex-1 flex-col">
              <div className="flex min-h-0 flex-1 items-center justify-center overflow-auto bg-[#E8E8ED]/75 p-4">
                {current && (
                  <img
                    onContextMenu={(e) => {
                      e.preventDefault();
                      if (!busy && !task) void handleDelete(activeTab, current.index);
                    }}
                    src={mediaUrl(backend, activeTab, current.index, mediaVer)}
                    alt={current.name}
                    className="max-h-full max-w-full rounded-[10px] bg-white object-contain shadow-md"
                  />
                )}
              </div>

              <div className="flex gap-2 overflow-x-auto border-t border-black/[0.07] bg-[#F9F9FB] px-4 py-2.5">
                {pages.map((pg, idx) => (
                  <button
                    key={`${activeTab}-${idx}`}
                    type="button"
                    onClick={() => setSelectedIndex(idx)}
                    className={`flex shrink-0 items-center gap-2 rounded-[10px] border px-2.5 py-1.5 text-xs transition ${
                      idx === selectedIndex
                        ? 'border-[#0071EC] bg-[#EEF6FF] font-semibold text-[#004FA8]'
                        : 'border-black/[0.10] bg-white text-[#1D1D1F] hover:bg-black/[0.03]'
                    }`}
                  >
                    <span className="font-mono text-[11px] text-[rgba(60,60,67,0.68)]">P{idx + 1}</span>
                    <span className="max-w-[120px] truncate">{pg.name}</span>
                  </button>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
