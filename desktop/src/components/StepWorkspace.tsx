import { CheckCircle2, Circle, Clock3, FileImage, Layers } from 'lucide-react';
import { mediaUrl } from '../api';
import type { BackendConfig, WorkspaceState } from '../types';

interface StepWorkspaceProps {
  stepIndex: number;
  state: WorkspaceState;
  backend: BackendConfig;
  onBackHome: () => void;
}

const STEP_DESCRIPTIONS = [
  '导入空白试卷或教师手写答案卷（PDF / 照片 / 扫描），确定版面与纸型。',
  '识别试题与参考答案，在可视化画布中微调题框并批量确认。',
  '按批次导入或扫描学生作业，选择快速 / 精确模式批改并匹配名单。',
  '集中快刷疑点、查看整卷批注画布，支持拖拽微调与 1/2/3/4/⌘Z 快捷键。',
  '导出带原卷或仅批注 PDF、套印校准、CUPS / SumatraPDF 直打与生成讲评卷。',
];

export function StepWorkspace({ stepIndex, state, backend, onBackHome }: StepWorkspaceProps) {
  const title = state.steps.names[stepIndex] ?? `步骤 ${stepIndex + 1}`;
  const status = state.steps.states[stepIndex] ?? '未开始';
  const counts = state.project.counts;

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-6 px-8 py-7">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="flex items-center gap-2.5">
            <span className="inline-flex h-7 w-7 items-center justify-center rounded-lg bg-[#0E232B] text-xs font-bold text-white">
              {stepIndex + 1}
            </span>
            <h1 className="text-xl font-bold text-slate-900">{title}</h1>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium ${
                status === '已完成'
                  ? 'bg-emerald-50 text-emerald-700'
                  : status === '进行中'
                    ? 'bg-amber-50 text-amber-700'
                    : 'bg-slate-100 text-slate-500'
              }`}
            >
              {status === '已完成' ? (
                <CheckCircle2 className="h-3.5 w-3.5" />
              ) : status === '进行中' ? (
                <Clock3 className="h-3.5 w-3.5" />
              ) : (
                <Circle className="h-3 w-3" />
              )}
              {status}
            </span>
          </div>
          <p className="mt-1.5 text-sm text-slate-500">{STEP_DESCRIPTIONS[stepIndex]}</p>
        </div>

        <button
          type="button"
          onClick={onBackHome}
          className="rounded-lg border border-slate-200 bg-white px-3.5 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          返回首页
        </button>
      </div>

      {/* Live Project Metrics */}
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          ['试题底图', `${counts.blank_pages} 页`],
          ['已确认题目', `${counts.confirmed_questions} / ${counts.questions}`],
          ['学生作业', `${counts.submissions} 份（${counts.batches} 批）`],
          ['待复核疑点', `${state.steps.pending_review} 题`],
        ].map(([label, val]) => (
          <div key={label} className="rounded-xl border border-slate-200 bg-white px-4 py-3.5 shadow-2xs">
            <div className="text-xs text-slate-500">{label}</div>
            <div className="mt-1 text-lg font-semibold text-slate-900">{val}</div>
          </div>
        ))}
      </div>

      {/* Live Blank Page Preview via Binary Media Stream */}
      {counts.blank_pages > 0 && (
        <div className="rounded-2xl border border-slate-200 bg-white p-5 shadow-2xs">
          <div className="mb-3 flex items-center gap-2 text-sm font-semibold text-slate-800">
            <FileImage className="h-4 w-4 text-teal-600" />
            当前项目试题页面预览（经本地二进制流加载）
          </div>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 md:grid-cols-4">
            {Array.from({ length: Math.min(counts.blank_pages, 8) }).map((_, idx) => (
              <div key={idx} className="overflow-hidden rounded-xl border border-slate-200 bg-slate-50">
                <img
                  src={mediaUrl(backend, 'blank', idx)}
                  alt={`第 ${idx + 1} 面`}
                  className="aspect-[210/297] w-full object-contain bg-white"
                />
                <div className="border-t border-slate-100 px-2.5 py-1.5 text-center text-xs text-slate-500">
                  第 {idx + 1} 面
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* Roadmap Banner for Milestone 2 / 3 */}
      <div className="flex items-start gap-3.5 rounded-2xl border border-teal-200/80 bg-teal-50/60 p-5 text-sm text-teal-950">
        <Layers className="mt-0.5 h-5 w-5 shrink-0 text-teal-600" />
        <div>
          <div className="font-semibold">Milestone 1 底座已连通 · 下一步迁移交互工作流</div>
          <p className="mt-1 leading-relaxed text-teal-900/80">
            本步骤的底层项目状态、媒体流与配置已接入 Python <code className="rounded bg-white/80 px-1 py-0.5 text-xs">core/</code> 引擎。
            接下来在 Milestone 2（导入试题、识别与核对答案、扫卷批改）和 Milestone 3（Canvas 60fps 疑点快刷与打印讲评）中将逐步替换为完整的现代交互视图。
          </p>
        </div>
      </div>
    </div>
  );
}
