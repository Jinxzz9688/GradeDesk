import {
  ArrowRight,
  Clock,
  FilePlus2,
  FolderOpen,
  Printer,
  Settings2,
  Sparkles,
  Users,
} from 'lucide-react';
import type { Classroom, DraftInfo, RecentProject, WorkspaceState } from '../types';

interface HomeViewProps {
  state: WorkspaceState;
  classes: Classroom[];
  recent: RecentProject[];
  draft: DraftInfo | null;
  busy: boolean;
  onSelectWorkingClass: (classId: string) => void;
  onNewProject: () => void;
  onOpenProjectPicker: () => void;
  onOpenRecent: (path: string) => void;
  onOpenClasses: () => void;
  onOpenEquipment: () => void;
  onOpenModels: () => void;
  onEnterStep: (stepIndex: number) => void;
}

export function HomeView({
  state,
  classes,
  recent,
  draft,
  busy,
  onSelectWorkingClass,
  onNewProject,
  onOpenProjectPicker,
  onOpenRecent,
  onOpenClasses,
  onOpenEquipment,
  onOpenModels,
  onEnterStep,
}: HomeViewProps) {
  const activeClass = classes.find((c) => c.id === state.working_class_id);
  const paperText = `${state.equipment.paper[0]} × ${state.equipment.paper[1]} mm`;

  return (
    <div className="mx-auto flex w-full max-w-5xl flex-col gap-5 px-8 py-7">
      {/* Header Row — Apple Large Title & Tinted/Secondary actions (buttons.md: save Prominent for primary CTA) */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-[26px] font-bold tracking-tight text-[#1D1D1F]">作业首页</h1>
          <p className="mt-1 text-[13.5px] text-[rgba(60,60,67,0.75)]">
            导入空白试卷与学生作业，AI 初批后集中快刷疑点，支持电子批注留档与原卷精准套印。
          </p>
        </div>
        <div className="flex items-center gap-2.5">
          <button
            type="button"
            onClick={onOpenModels}
            title={state.route_summary?.fast_label || '配置 AI 模型中心与工序路由'}
            className="apple-btn-secondary inline-flex items-center gap-2 px-3.5 py-2 text-[13px]"
          >
            <Sparkles className="h-4 w-4 text-[#0071EC]" />
            <span>
              {state.model_configured
                ? `模型中心 · ${state.route_summary?.active_vendor_name || '已就绪'}`
                : '配置 AI 模型中心'}
            </span>
            {state.model_configured && state.route_summary?.heterogeneous && (
              <span className="rounded-full bg-[#EEF2FF] px-2 py-0.5 text-[11px] font-semibold text-[#3730A3]">
                异构双盲
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={onOpenEquipment}
            className="apple-btn-tinted inline-flex items-center gap-2 px-3.5 py-2 text-[13px]"
          >
            <Printer className="h-4 w-4" />
            设备与纸张 · {paperText}
          </button>
        </div>
      </div>

      {/* Draft Recovery Banner */}
      {draft?.exists && (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-[16px] border border-[#F5D08A] bg-[#FFF8EB] px-5 py-3.5 text-[13.5px] text-[#7A4300]">
          <span>
            检测到一份未保存的本机草稿（{draft.questions ?? 0} 题，{draft.submissions ?? 0} 份作业）。
          </span>
          <button
            type="button"
            disabled={busy}
            onClick={() => onOpenRecent(draft.path)}
            className="rounded-[8px] bg-[#C96A00] px-3.5 py-1.5 text-xs font-semibold text-white transition hover:bg-[#A85700] disabled:opacity-50"
          >
            恢复草稿
          </button>
        </div>
      )}

      {/* Working Class Bar */}
      <div className="apple-card flex flex-wrap items-center justify-between gap-3 px-5 py-3.5">
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-[13.5px] font-medium text-[rgba(60,60,67,0.75)]">常用班级</span>
          <select
            value={state.working_class_id}
            onChange={(e) => onSelectWorkingClass(e.target.value)}
            disabled={busy}
            className="rounded-[10px] border border-black/[0.12] bg-[#F5F5F7] px-3 py-1.5 text-[13.5px] font-medium text-[#1D1D1F] outline-none transition focus:border-[#007AFF] focus:bg-white"
          >
            <option value="">不选班级（快速试批）</option>
            {classes.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
          {activeClass && (
            <span className="rounded-full bg-[rgba(0,113,236,0.10)] px-2.5 py-0.5 text-xs font-semibold text-[#0062CE]">
              {activeClass.students.length} 名学生
            </span>
          )}
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onOpenClasses}
            className="apple-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
          >
            <Users className="h-3.5 w-3.5 text-[rgba(60,60,67,0.75)]" />
            管理班级名单
          </button>
          <button
            type="button"
            onClick={onOpenEquipment}
            className="apple-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs"
          >
            <Settings2 className="h-3.5 w-3.5 text-[rgba(60,60,67,0.75)]" />
            批注样式与设备
          </button>
        </div>
      </div>

      {/* Primary Action Cards — Single Prominent Button in the primary card */}
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
        <div className="apple-card flex flex-col justify-between p-6 transition hover:shadow-md">
          <div>
            <div className="mb-3.5 inline-flex h-10 w-10 items-center justify-center rounded-[12px] bg-[rgba(0,113,236,0.10)] text-[#0071EC]">
              <FilePlus2 className="h-5 w-5" />
            </div>
            <h2 className="text-[17px] font-semibold tracking-tight text-[#1D1D1F]">批改新作业</h2>
            <p className="mt-1.5 text-[13.5px] leading-relaxed text-[rgba(60,60,67,0.75)]">
              新建空白作业项目，默认预置小学语文等学科规则包，导入 PDF、照片或扫描件即可按步完成核对与套印导出。
            </p>
          </div>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={busy}
              onClick={onNewProject}
              className="apple-btn-prominent inline-flex items-center gap-2 px-4 py-2.5 text-[13.5px] disabled:opacity-50"
            >
              开始新作业
              <ArrowRight className="h-4 w-4" />
            </button>
            {state.project.has_content && (
              <button
                type="button"
                onClick={() => onEnterStep(0)}
                className="text-xs font-semibold text-[#0062CE] hover:underline"
              >
                继续当前项目（{state.project.name}）
              </button>
            )}
          </div>
        </div>

        <div className="apple-card flex flex-col justify-between p-6 transition hover:shadow-md">
          <div>
            <div className="mb-3.5 inline-flex h-10 w-10 items-center justify-center rounded-[12px] bg-black/[0.05] text-[#1D1D1F]">
              <FolderOpen className="h-5 w-5" />
            </div>
            <h2 className="text-[17px] font-semibold tracking-tight text-[#1D1D1F]">继续已有作业</h2>
            <p className="mt-1.5 text-[13.5px] leading-relaxed text-[rgba(60,60,67,0.75)]">
              打开本地保存的 <code className="rounded-[6px] bg-black/[0.05] px-1.5 py-0.5 font-mono text-xs text-[#1D1D1F]">.gradedesk.json</code> 项目文件，继续核对疑点或打印讲评。
            </p>
          </div>
          <div className="mt-5">
            <button
              type="button"
              disabled={busy}
              onClick={onOpenProjectPicker}
              className="apple-btn-secondary inline-flex items-center gap-2 px-4 py-2.5 text-[13.5px] disabled:opacity-50"
            >
              打开本地项目…
            </button>
          </div>
        </div>
      </div>

      {/* Grouped Recent Projects List (lists-and-tables.md: inset grouped style) */}
      <div className="apple-card overflow-hidden">
        <div className="flex items-center justify-between border-b border-black/[0.07] px-6 py-3.5">
          <div className="flex items-center gap-2">
            <Clock className="h-4 w-4 text-[rgba(60,60,67,0.68)]" />
            <h3 className="text-[14px] font-semibold text-[#1D1D1F]">最近作业</h3>
          </div>
          <span className="text-xs font-medium text-[rgba(60,60,67,0.75)]">{recent.length} 条记录</span>
        </div>

        {recent.length === 0 ? (
          <div className="px-6 py-10 text-center text-[13.5px] text-[rgba(60,60,67,0.75)]">
            暂无历史作业记录。点击上方「开始新作业」或「打开本地项目」开始。
          </div>
        ) : (
          <div className="divide-y divide-black/[0.06]">
            {recent.slice(0, 10).map((item) => (
              <button
                key={item.path}
                type="button"
                disabled={busy}
                onClick={() => onOpenRecent(item.path)}
                className="flex w-full items-center justify-between px-6 py-3.5 text-left transition hover:bg-black/[0.025] disabled:opacity-50"
              >
                <div className="min-w-0 pr-4">
                  <div className="truncate text-[13.5px] font-medium text-[#1D1D1F]">{item.name}</div>
                  <div className="mt-0.5 truncate text-xs text-[rgba(60,60,67,0.68)]">{item.path}</div>
                </div>
                <div className="shrink-0 font-mono text-xs text-[rgba(60,60,67,0.68)]">{item.saved_at || '—'}</div>
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
