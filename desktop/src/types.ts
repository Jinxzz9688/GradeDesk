export type StepStatus = '未开始' | '进行中' | '已完成';

export interface BackendConfig {
  url: string;
  token: string;
}

export interface SystemInfo {
  platform: 'macos' | 'windows' | 'linux';
  app_name: string;
  version: string;
  steps: string[];
  papers: Record<string, [number, number]>;
  equipment_options: { key: string; label: string }[];
  providers: Record<string, { url: string; model: string }>;
  mode_connections: string[];
  mode_labels: Record<string, string>;
  mode_help: Record<string, string>;
  flash_url: string;
  relay_url: string;
  ocr_models: string[];
  check_styles: string[];
  data_dir: string;
  workspace_folder: string;
}

export interface ProjectCounts {
  blank_pages: number;
  context_pages: number;
  questions: number;
  confirmed_questions: number;
  submissions: number;
  batches: number;
  runs: number;
}

export interface EquipmentConfig {
  items: string[];
  paper: [number, number];
}

export interface MarkOptions {
  wrong: 'circle' | 'cross';
  hide_correct: boolean;
  check_pct?: number;
  wrong_pct?: number;
  tick?: string;
}

export interface WorkspaceState {
  project: {
    id: string;
    name: string;
    path: string | null;
    dirty: boolean;
    has_content: boolean;
    revision: number;
    paper: [number, number];
    counts: ProjectCounts;
  };
  steps: {
    names: string[];
    states: StepStatus[];
    pending_review: number;
  };
  working_class_id: string;
  model_configured: boolean;
  model_error: string | null;
  equipment: EquipmentConfig;
  devices: Record<string, string>;
  marks: MarkOptions;
  notices?: string[];
}

export interface RecentProject {
  path: string;
  name: string;
  saved_at: string;
}

export interface Student {
  id: string;
  number: string;
  name: string;
}

export interface Classroom {
  id: string;
  name: string;
  archived: number;
  students: Student[];
}

export interface ModelFields {
  provider: string;
  url: string;
  model: string;
  key: string;
  qwen_stream: boolean;
  rev_provider: string;
  rev_url: string;
  rev_model: string;
  rev_key: string;
  rev_output: string;
  rev_stream: boolean;
  dual_enabled: boolean;
  dual_scope: string;
  ocr_enabled: boolean;
  ocr_model: string;
  ocr_url: string;
  ocr_key: string;
  mode_connection: string;
  mode_flash_key: string;
  mode_relay_key: string;
  mode_relay_url: string;
  legacy_grade: boolean;
  call_limit: string;
  token_limit: string;
  timeout_seconds: string;
  max_output_tokens: string;
  parallel_limit: string;
}

export interface ModelSettings {
  fields: ModelFields;
  providers: Record<string, [string, string, string]>;
  reviewers: Record<string, [string, string, string, string, boolean]>;
  configured: boolean;
  error: string | null;
}

export interface DetectedDevice {
  name: string;
  note: string;
}

export interface DeviceDetection {
  scanners: DetectedDevice[];
  printers: DetectedDevice[];
}
