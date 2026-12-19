import { invoke } from '@tauri-apps/api/core';
import { open as dialogOpen, save as dialogSave } from '@tauri-apps/plugin-dialog';
import type {
  BackendConfig,
  Classroom,
  DeviceDetection,
  EquipmentConfig,
  MarkOptions,
  ModelFields,
  ModelSettings,
  RecentProject,
  Student,
  SystemInfo,
  WorkspaceState,
} from './types';

let cachedConfig: BackendConfig | null = null;

function isTauriRuntime(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window;
}

export async function getBackendConfig(): Promise<BackendConfig> {
  if (cachedConfig) return cachedConfig;
  if (isTauriRuntime()) {
    cachedConfig = await invoke<BackendConfig>('get_backend_config');
    return cachedConfig;
  }
  const url = import.meta.env.VITE_BACKEND_URL || 'http://127.0.0.1:8765';
  const token = import.meta.env.VITE_BACKEND_TOKEN || '';
  cachedConfig = { url, token };
  return cachedConfig;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const { url, token } = await getBackendConfig();
  const headers: Record<string, string> = {
    ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
  };
  const resp = await fetch(`${url}${path}`, { ...init, headers: { ...headers, ...(init?.headers as Record<string, string> | undefined) } });
  const text = await resp.text();
  const data = text ? JSON.parse(text) : {};
  if (!resp.ok) {
    throw new Error(typeof data?.detail === 'string' ? data.detail : `请求失败 (${resp.status})`);
  }
  return data as T;
}

export async function waitForBackend(timeoutMs = 8000): Promise<void> {
  const { url } = await getBackendConfig();
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const resp = await fetch(`${url}/api/health`);
      if (resp.ok) return;
    } catch {
      // retry until backend binds
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error('无法连接到本机 GradeDesk Python 引擎，请检查 .venv 环境。');
}

export function mediaUrl(config: BackendConfig, kind: 'blank' | 'context', index: number): string {
  const q = config.token ? `?token=${encodeURIComponent(config.token)}` : '';
  return `${config.url}/api/media/${kind}/${index}${q}`;
}

export const api = {
  systemInfo: () => request<SystemInfo>('/api/system/info'),
  detectDevices: () => request<DeviceDetection>('/api/system/devices/detect', { method: 'POST' }),
  openPath: (path: string) => request<{ ok: boolean }>('/api/system/open-path', { method: 'POST', body: JSON.stringify({ path }) }),
  openPrintSettings: () => request<{ ok: boolean }>('/api/system/open-print-settings', { method: 'POST' }),

  projectState: () => request<WorkspaceState>('/api/projects/state'),
  recentProjects: () => request<{ items: RecentProject[] }>('/api/projects/recent'),
  newProject: () => request<WorkspaceState>('/api/projects/new', { method: 'POST' }),
  openProject: (path: string) => request<WorkspaceState>('/api/projects/open', { method: 'POST', body: JSON.stringify({ path }) }),
  saveProject: (path?: string) => request<WorkspaceState>('/api/projects/save', { method: 'POST', body: JSON.stringify({ path: path ?? null }) }),
  setWorkingClass: (class_id: string) => request<WorkspaceState>('/api/projects/working-class', { method: 'POST', body: JSON.stringify({ class_id }) }),

  listClasses: (includeArchived = false) => request<{ items: Classroom[] }>(`/api/classes?include_archived=${includeArchived ? 'true' : 'false'}`),
  createClass: (name: string) => request<{ id: string; classes: Classroom[] }>('/api/classes', { method: 'POST', body: JSON.stringify({ name }) }),
  renameClass: (classId: string, name: string) => request<{ id: string; classes: Classroom[] }>(`/api/classes/${classId}`, { method: 'PATCH', body: JSON.stringify({ name }) }),
  archiveClass: (classId: string, archived: boolean) => request<{ id: string; classes: Classroom[] }>(`/api/classes/${classId}/archive`, { method: 'POST', body: JSON.stringify({ archived }) }),
  updateStudents: (classId: string, students: Student[]) => request<{ id: string; students: Student[] }>(`/api/classes/${classId}/students`, { method: 'PUT', body: JSON.stringify({ students }) }),
  importRoster: (classId: string, path: string, sheet_name?: string) =>
    request<{ id: string; sheet: string; sheets: string[]; count: number; students: Student[] }>(
      `/api/classes/${classId}/import-roster`,
      { method: 'POST', body: JSON.stringify({ path, sheet_name: sheet_name ?? null }) },
    ),

  getModelSettings: () => request<ModelSettings>('/api/settings/models'),
  saveModelSettings: (fields: Partial<ModelFields>) =>
    request<ModelSettings>('/api/settings/models', { method: 'PUT', body: JSON.stringify({ fields }) }),

  getEquipmentSettings: () => request<{ equipment: EquipmentConfig; devices: Record<string, string> }>('/api/settings/equipment'),
  saveEquipmentSettings: (items: string[], paper: [number, number] | string, devices?: Record<string, string>) =>
    request<{ equipment: EquipmentConfig; devices: Record<string, string> }>('/api/settings/equipment', {
      method: 'PUT',
      body: JSON.stringify({ items, paper, devices: devices ?? null }),
    }),

  getMarkSettings: () => request<MarkOptions>('/api/settings/marks'),
  saveMarkSettings: (options: MarkOptions) => request<MarkOptions>('/api/settings/marks', { method: 'PUT', body: JSON.stringify(options) }),
};

export async function pickOpenFile(title: string, extensions: string[]): Promise<string | null> {
  if (!isTauriRuntime()) {
    return window.prompt(`${title}（请输入完整文件路径）`);
  }
  const selected = await dialogOpen({
    title,
    multiple: false,
    filters: [{ name: title, extensions }],
  });
  return typeof selected === 'string' ? selected : null;
}

export async function pickSaveFile(title: string, defaultPath: string, extensions: string[]): Promise<string | null> {
  if (!isTauriRuntime()) {
    return window.prompt(`${title}（请输入保存文件路径）`, defaultPath);
  }
  const selected = await dialogSave({
    title,
    defaultPath,
    filters: [{ name: title, extensions }],
  });
  return typeof selected === 'string' ? selected : null;
}
