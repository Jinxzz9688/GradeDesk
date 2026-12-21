import { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  Check,
  Circle,
  FileText,
  FolderOpen,
  GraduationCap,
  Home,
  Loader2,
  Power,
  Save,
  SaveAll,
  Settings,
  Sparkles,
  Users,
} from 'lucide-react';
import {
  ApiError,
  api,
  getBackendConfig,
  pickOpenFile,
  pickSaveFile,
  waitForBackend,
} from './api';
import { ClassModal } from './components/ClassModal';
import { EquipmentModal } from './components/EquipmentModal';
import { HomeView } from './components/HomeView';
import { LearningModal } from './components/LearningModal';
import { LogsModal } from './components/LogsModal';
import { Modal } from './components/Modal';
import { ModelsModal } from './components/ModelsModal';
import { Step1SetupView } from './components/Step1SetupView';
import { Step2AnswersView } from './components/Step2AnswersView';
import { Step3GradingView } from './components/Step3GradingView';
import { Step4ReviewView } from './components/Step4ReviewView';
import { Step5PrintView } from './components/Step5PrintView';
import type { BackendConfig, Classroom, DraftInfo, RecentProject, SystemInfo, WorkspaceState } from './types';

type ActiveView = 'home' | number;

export default function App() {
  const [backend, setBackend] = useState<BackendConfig | null>(null);
  const [info, setInfo] = useState<SystemInfo | null>(null);
  const [state, setState] = useState<WorkspaceState | null>(null);
  const [classes, setClasses] = useState<Classroom[]>([]);
  const [recent, setRecent] = useState<RecentProject[]>([]);
  const [draft, setDraft] = useState<DraftInfo | null>(null);

  const [view, setView] = useState<ActiveView>('home');
  const [bootError, setBootError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<string | null>(null);

  const [classesOpen, setClassesOpen] = useState(false);
  const [learningOpen, setLearningOpen] = useState(false);
  const [modelsOpen, setModelsOpen] = useState(false);
  const [equipmentOpen, setEquipmentOpen] = useState(false);
  const [logsOpen, setLogsOpen] = useState(false);
  const [stopped, setStopped] = useState(false);
  const [conflict, setConflict] = useState<{
    message: string;
    code?: string;
    targetPath: string | null;
    pendingAction: 'save' | 'open' | 'new';
  } | null>(null);

  const notify = useCallback((msg: string) => {
    setToast(msg);
  }, []);

  useEffect(() => {
    if (!toast) return;
    const timer = window.setTimeout(() => setToast(null), 3200);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const refreshAll = useCallback(async () => {
    const [nextState, nextClasses, nextRecent, nextDraft] = await Promise.all([
      api.projectState(),
      api.listClasses(false),
      api.recentProjects(),
      api.draftInfo().catch(() => null),
    ]);
    setState(nextState);
    setClasses(nextClasses.items);
    setRecent(nextRecent.items);
    setDraft(nextDraft?.exists ? nextDraft : null);
  }, []);

  useEffect(() => {
    let cancelled = false;
    async function boot() {
      try {
        const cfg = await getBackendConfig();
        await waitForBackend();
        const sysInfo = await api.systemInfo();
        if (cancelled) return;
        setBackend(cfg);
        setInfo(sysInfo);
        await refreshAll();
      } catch (e) {
        if (!cancelled) setBootError((e as Error).message);
      }
    }
    void boot();
    return () => {
      cancelled = true;
    };
  }, [refreshAll]);

  async function withBusy(fn: () => Promise<void>) {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      notify(`操作失败：${(e as Error).message}`);
    } finally {
      setBusy(false);
    }
  }

  async function handleNewProject(discardUnsaved = false) {
    setBusy(true);
    try {
      const next = await api.newProject(discardUnsaved);
      setConflict(null);
      setState(next);
      setView(0);
      notify('已新建空白作业项目');
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && !discardUnsaved) {
        if (e.code === 'task_busy') {
          notify(e.message);
        } else {
          setConflict({ message: e.message, code: e.code, targetPath: state?.project.path ?? null, pendingAction: 'new' });
        }
      } else {
        notify(`操作失败：${(e as Error).message}`);
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleOpenPicker() {
    const path = await pickOpenFile('打开 GradeDesk 项目', ['json']);
    if (!path) return;
    await handleOpenRecent(path);
  }

  async function handleOpenRecent(path: string, discardUnsaved = false) {
    setBusy(true);
    try {
      const next = await api.openProject(path, discardUnsaved);
      setConflict(null);
      setState(next);
      const [rec, nextDraft] = await Promise.all([api.recentProjects(), api.draftInfo().catch(() => null)]);
      setRecent(rec.items);
      setDraft(nextDraft?.exists ? nextDraft : null);
      setView(0);
      const notice = next.notices?.length ? `（提示：${next.notices.join('；')}）` : '';
      notify(`已打开：${next.project.name}${notice}`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && !discardUnsaved) {
        if (e.code === 'task_busy') {
          notify(e.message);
        } else {
          setConflict({ message: e.message, code: e.code, targetPath: path, pendingAction: 'open' });
        }
      } else {
        notify(`操作失败：${(e as Error).message}`);
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleSave(saveAs = false) {
    let targetPath: string | undefined;
    if (saveAs && state) {
      const picked = await pickSaveFile(
        '另存为 GradeDesk 项目',
        `${state.project.name || '作业项目'}.gradedesk.json`,
        ['json'],
      );
      if (!picked) return;
      targetPath = picked;
    }
    setBusy(true);
    try {
      const next = await api.saveProject(targetPath);
      setConflict(null);
      setState(next);
      const rec = await api.recentProjects();
      setRecent(rec.items);
      notify(`已保存：${next.project.name}`);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409 && !saveAs) {
        if (e.code === 'task_busy') {
          notify(e.message);
        } else {
          setConflict({ message: e.message, code: e.code, targetPath: state?.project.path ?? null, pendingAction: 'save' });
        }
      } else {
        notify(`操作失败：${(e as Error).message}`);
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleWorkingClass(classId: string) {
    await withBusy(async () => {
      const next = await api.setWorkingClass(classId);
      setState(next);
    });
  }

  async function handleShutdown() {
    await withBusy(async () => {
      await api.shutdown();
      setStopped(true);
      window.setTimeout(() => {
        try {
          window.close();
        } catch {
          // browsers may block closing tabs not opened by script
        }
      }, 250);
    });
  }

  if (stopped) {
    return (
      <div className="flex h-full items-center justify-center bg-[#F2F2F7] p-8">
        <div className="apple-card max-w-md p-7 text-center">
          <h1 className="text-[17px] font-semibold tracking-tight text-[#1D1D1F]">纸羽本地服务已安全退出</h1>
          <p className="mt-2 text-[13.5px] text-[rgba(60,60,67,0.75)]">当前进度与草稿已保存，你可以直接关闭此窗口。</p>
        </div>
      </div>
    );
  }

  if (bootError) {
    return (
      <div className="flex h-full items-center justify-center bg-[#F2F2F7] p-8">
        <div className="apple-card max-w-lg p-7">
          <div className="flex items-center gap-2.5 text-[#C41E14]">
            <AlertCircle className="h-5 w-5" />
            <h1 className="text-[17px] font-semibold tracking-tight">无法连接本地 Python 核心引擎</h1>
          </div>
          <p className="mt-3 text-[13.5px] leading-relaxed text-[#1D1D1F]">{bootError}</p>
          <p className="mt-2 text-xs text-[rgba(60,60,67,0.75)]">
            如持续无法启动，请检查本机日志目录（macOS: ~/.cache/GradeDesk/logs，Windows: %LOCALAPPDATA%\GradeDesk\logs）。
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-2.5">
            <button
              type="button"
              onClick={() => window.location.reload()}
              className="apple-btn-prominent px-4 py-2 text-sm"
            >
              重试连接
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!state || !info || !backend) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-3 bg-[#F2F2F7] text-[rgba(60,60,67,0.75)]">
        <Loader2 className="h-7 w-7 animate-spin text-[#0071EC]" />
        <p className="text-[13.5px] font-medium">正在启动纸羽本地核心引擎…</p>
      </div>
    );
  }

  const saveLabel = state.project.dirty
    ? '有未保存修改'
    : state.project.path
      ? '已保存'
      : state.project.has_content
        ? '本机草稿'
        : '未保存';

  return (
    <div className="flex h-full w-full overflow-hidden bg-[#F2F2F7]">
      {/* Apple macOS Translucent Sidebar (sidebars.md & liquid-glass.md) */}
      <aside className="apple-sidebar flex w-[236px] shrink-0 flex-col text-[#1D1D1F] select-none">
        <div className="flex items-center gap-3 px-4 pt-5 pb-3.5">
          <img
            src="./logo.png"
            alt="纸羽"
            className="h-9 w-9 rounded-[10px] border border-black/[0.06] object-cover shadow-xs"
          />
          <div className="min-w-0">
            <div className="truncate text-[14px] font-semibold tracking-tight text-[#1D1D1F]">纸羽 · GradeDesk</div>
            <div className="text-[11px] font-medium text-[rgba(60,60,67,0.75)]">3.0 · 智能阅卷工作台</div>
          </div>
        </div>

        <div className="mx-3.5 h-[0.5px] bg-black/[0.08]" />

        <nav className="flex-1 space-y-0.5 overflow-y-auto px-2.5 py-3" aria-label="主导航">
          <button
            type="button"
            onClick={() => setView('home')}
            aria-current={view === 'home' ? 'page' : undefined}
            className={`flex w-full items-center gap-2.5 rounded-[10px] px-3 py-2 text-[13.5px] transition ${
              view === 'home'
                ? 'bg-[rgba(0,113,236,0.12)] font-semibold text-[#005BBF]'
                : 'font-normal text-[#1D1D1F] hover:bg-black/[0.05]'
            }`}
          >
            <Home className={`h-4 w-4 shrink-0 ${view === 'home' ? 'text-[#0071EC]' : 'text-[rgba(60,60,67,0.68)]'}`} />
            作业首页
          </button>

          <div className="pt-3.5 pb-1.5 px-3 text-[11px] font-semibold tracking-wide text-[rgba(60,60,67,0.68)]">
            批改流程
          </div>

          {state.steps.names.map((name, idx) => {
            const stepStatus = state.steps.states[idx];
            const active = view === idx;
            const pending = idx === 3 ? state.steps.pending_review : 0;
            return (
              <button
                key={name}
                type="button"
                onClick={() => setView(idx)}
                aria-current={active ? 'page' : undefined}
                className={`flex w-full items-center justify-between rounded-[10px] px-3 py-2 text-[13.5px] transition ${
                  active
                    ? 'bg-[rgba(0,113,236,0.12)] font-semibold text-[#005BBF]'
                    : 'font-normal text-[#1D1D1F] hover:bg-black/[0.05]'
                }`}
              >
                <span className="flex items-center gap-2.5 truncate">
                  {stepStatus === '已完成' ? (
                    <Check className="h-3.5 w-3.5 shrink-0 text-[#1E8E3E]" />
                  ) : stepStatus === '进行中' ? (
                    <span className="h-2 w-2 shrink-0 rounded-full bg-[#D97706]" />
                  ) : (
                    <Circle className="h-3 w-3 shrink-0 text-[rgba(60,60,67,0.38)]" />
                  )}
                  <span className="truncate">
                    {idx + 1}. {name}
                  </span>
                </span>
                {pending > 0 && (
                  <span className="ml-2 rounded-full bg-[#FFF4E0] px-2 py-0.5 font-mono text-[11px] font-semibold text-[#9A5B00]">
                    {pending}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        <div className="space-y-0.5 border-t border-black/[0.08] p-2.5">
          <div className="px-3 pb-1 pt-0.5 text-[11px] font-semibold tracking-wide text-[rgba(60,60,67,0.68)]">
            工具与设置
          </div>
          <button
            type="button"
            onClick={() => setClassesOpen(true)}
            className="flex w-full items-center gap-2.5 rounded-[10px] px-3 py-1.5 text-[13px] text-[#1D1D1F] transition hover:bg-black/[0.05]"
          >
            <Users className="h-4 w-4 text-[rgba(60,60,67,0.68)]" />
            班级与花名册
          </button>
          <button
            type="button"
            onClick={() => setLearningOpen(true)}
            className="flex w-full items-center gap-2.5 rounded-[10px] px-3 py-1.5 text-[13px] text-[#1D1D1F] transition hover:bg-black/[0.05]"
          >
            <GraduationCap className="h-4 w-4 text-[rgba(60,60,67,0.68)]" />
            班级讲评与学情
          </button>
          <button
            type="button"
            onClick={() => setEquipmentOpen(true)}
            className="flex w-full items-center gap-2.5 rounded-[10px] px-3 py-1.5 text-[13px] text-[#1D1D1F] transition hover:bg-black/[0.05]"
          >
            <Settings className="h-4 w-4 text-[rgba(60,60,67,0.68)]" />
            设备与样式设置
          </button>
          <button
            type="button"
            onClick={() => setLogsOpen(true)}
            className="flex w-full items-center gap-2.5 rounded-[10px] px-3 py-1.5 text-[13px] text-[#1D1D1F] transition hover:bg-black/[0.05]"
          >
            <FileText className="h-4 w-4 text-[rgba(60,60,67,0.68)]" />
            运行日志与诊断
          </button>
          <button
            type="button"
            disabled={busy}
            onClick={() => void handleShutdown()}
            className="flex w-full items-center gap-2.5 rounded-[10px] px-3 py-1.5 text-[13px] text-[#1D1D1F] transition hover:bg-black/[0.05] disabled:opacity-50"
          >
            <Power className="h-4 w-4 text-[rgba(60,60,67,0.68)]" />
            安全退出服务
          </button>
        </div>
      </aside>

      {/* Main Content Area */}
      <div className="flex min-w-0 flex-1 flex-col">
        {/* Apple Liquid Glass Floating Toolbar (toolbars.md & liquid-glass.md) */}
        <header className="apple-toolbar z-10 flex h-[52px] shrink-0 items-center justify-between px-5">
          <div className="flex min-w-0 items-center gap-3">
            <span className="truncate text-[14px] font-semibold tracking-tight text-[#1D1D1F]">{state.project.name}</span>
            <span
              className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-[11.5px] font-medium ${
                state.project.dirty
                  ? 'bg-[#FFF5E5] text-[#9A5B00]'
                  : state.project.path
                    ? 'bg-[#EAF8EE] text-[#156F33]'
                    : 'bg-black/[0.05] text-[rgba(60,60,67,0.75)]'
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  state.project.dirty
                    ? 'bg-[#D97706]'
                    : state.project.path
                      ? 'bg-[#1E8E3E]'
                      : 'bg-[rgba(60,60,67,0.45)]'
                }`}
              />
              {saveLabel}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleOpenPicker()}
              className="apple-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
            >
              <FolderOpen className="h-3.5 w-3.5 text-[rgba(60,60,67,0.75)]" />
              打开
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSave(false)}
              className="apple-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
            >
              <Save className="h-3.5 w-3.5 text-[rgba(60,60,67,0.75)]" />
              保存
            </button>
            <button
              type="button"
              disabled={busy}
              onClick={() => void handleSave(true)}
              className="apple-btn-secondary inline-flex items-center gap-1.5 px-3 py-1.5 text-xs disabled:opacity-50"
            >
              <SaveAll className="h-3.5 w-3.5 text-[rgba(60,60,67,0.75)]" />
              另存为
            </button>

            <button
              type="button"
              onClick={() => setModelsOpen(true)}
              title={
                state.route_summary?.fast_label
                  ? `当前快速链路：${state.route_summary.fast_label}`
                  : '点击配置 AI 模型与工序路由'
              }
              className={`ml-1 inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-semibold transition ${
                state.model_configured
                  ? 'bg-[rgba(0,113,236,0.11)] text-[#0062CE] hover:bg-[rgba(0,113,236,0.17)]'
                  : 'bg-black/[0.06] text-[rgba(60,60,67,0.75)] hover:bg-black/[0.10]'
              }`}
            >
              <Sparkles className="h-3.5 w-3.5" />
              <span>
                {state.model_configured
                  ? `${state.route_summary?.active_vendor_name || '模型'} 已就绪`
                  : '配置模型'}
              </span>
              {state.model_configured && state.route_summary?.heterogeneous && (
                <span className="rounded-full bg-[#EEF2FF] px-1.5 py-0.2 text-[10px] font-semibold text-[#3730A3]">
                  异构
                </span>
              )}
              {state.model_configured && state.route_summary?.local_only && (
                <span className="rounded-full bg-[#EAF8EE] px-1.5 py-0.2 text-[10px] font-semibold text-[#156F33]">
                  离线
                </span>
              )}
            </button>
          </div>
        </header>

        {/* Scrollable Workspace */}
        <main className="min-h-0 flex-1 overflow-y-auto">
          {view === 'home' ? (
            <HomeView
              state={state}
              classes={classes}
              recent={recent}
              draft={draft}
              busy={busy}
              onSelectWorkingClass={(cid) => void handleWorkingClass(cid)}
              onNewProject={() => void handleNewProject()}
              onOpenProjectPicker={() => void handleOpenPicker()}
              onOpenRecent={(p) => void handleOpenRecent(p)}
              onOpenClasses={() => setClassesOpen(true)}
              onOpenEquipment={() => setEquipmentOpen(true)}
              onOpenModels={() => setModelsOpen(true)}
              onEnterStep={(idx) => setView(idx)}
            />
          ) : view === 0 ? (
            <Step1SetupView
              backend={backend}
              info={info}
              state={state}
              onStateChange={setState}
              onNotify={notify}
              onOpenModels={() => setModelsOpen(true)}
              onGoStep={(idx) => setView(idx)}
            />
          ) : view === 1 ? (
            <Step2AnswersView
              backend={backend}
              state={state}
              onStateChange={setState}
              onNotify={notify}
              onGoStep={(idx) => setView(idx)}
            />
          ) : view === 2 ? (
            <Step3GradingView
              backend={backend}
              info={info}
              state={state}
              classes={classes}
              onStateChange={setState}
              onNotify={notify}
              onOpenModels={() => setModelsOpen(true)}
              onGoStep={(idx) => setView(idx)}
            />
          ) : view === 3 ? (
            <Step4ReviewView
              backend={backend}
              state={state}
              onStateChange={setState}
              onNotify={notify}
              onGoStep={(idx) => setView(idx)}
            />
          ) : (
            <Step5PrintView
              state={state}
              onStateChange={setState}
              onNotify={notify}
              onOpenEquipment={() => setEquipmentOpen(true)}
              onOpenLearning={() => setLearningOpen(true)}
            />
          )}
        </main>

        {/* Status Footer */}
        <footer className="apple-footer flex h-7 shrink-0 items-center justify-between px-5 text-[11.5px] text-[rgba(60,60,67,0.75)]">
          <span className="truncate font-medium">{toast ?? '就绪'}</span>
          <span className="font-mono text-[11px]">
            {backend.url.replace('http://', '')} · {state.project.paper[0]}×{state.project.paper[1]}mm
          </span>
        </footer>
      </div>

      {/* Modals */}
      <ClassModal
        open={classesOpen}
        onClose={() => setClassesOpen(false)}
        onUpdated={refreshAll}
        onNotify={notify}
      />
      <LearningModal
        open={learningOpen}
        classes={classes}
        onClose={() => setLearningOpen(false)}
        onNotify={notify}
      />
      <ModelsModal
        open={modelsOpen}
        info={info}
        onClose={() => setModelsOpen(false)}
        onSaved={refreshAll}
        onNotify={notify}
      />
      <EquipmentModal
        open={equipmentOpen}
        info={info}
        onClose={() => setEquipmentOpen(false)}
        onSaved={refreshAll}
        onNotify={notify}
      />
      <LogsModal
        open={logsOpen}
        onClose={() => setLogsOpen(false)}
        onNotify={notify}
      />
      <Modal
        open={Boolean(conflict)}
        title={conflict?.code === 'review_sidecar_conflict' ? '检测到待合并的外部批注' : '检测到项目文件冲突'}
        subtitle={
          conflict?.code === 'review_sidecar_conflict'
            ? '其他窗口写入了新的教师批注记录（.review.json），为防止丢失已暂停覆盖，请选择处理方式：'
            : '磁盘上的项目文件已被其他窗口更新，请选择处理方式：'
        }
        widthClass="max-w-lg"
        onClose={() => setConflict(null)}
        footer={
          <div className="flex flex-wrap justify-end gap-2">
            <button
              type="button"
              onClick={() => setConflict(null)}
              className="rounded-lg border border-slate-300 bg-white px-3.5 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
            >
              取消
            </button>
            {conflict?.targetPath && (
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  const target = conflict.targetPath!;
                  const action = conflict.pendingAction;
                  if (action === 'new') {
                    void handleNewProject(true);
                  } else {
                    void handleOpenRecent(target, true);
                  }
                }}
                className="rounded-lg border border-red-200 bg-red-50 px-3.5 py-1.5 text-sm font-medium text-red-700 hover:bg-red-100 disabled:opacity-50"
              >
                {conflict.pendingAction === 'new' ? '放弃未保存修改并新建' : '放弃本地修改，重新加载磁盘版本'}
              </button>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={() => {
                setConflict(null);
                void handleSave(true);
              }}
              className="apple-btn-prominent px-3.5 py-1.5 text-sm disabled:opacity-50"
            >
              另存为当前版本
            </button>
          </div>
        }
      >
        <p className="text-sm leading-relaxed text-slate-700">{conflict?.message}</p>
      </Modal>
    </div>
  );
}
