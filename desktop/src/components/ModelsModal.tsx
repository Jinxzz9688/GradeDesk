import { useEffect, useState } from 'react';
import { Eye, EyeOff, KeyRound, ShieldCheck } from 'lucide-react';
import { api } from '../api';
import type { ModelFields, SystemInfo } from '../types';
import { Modal } from './Modal';

interface ModelsModalProps {
  open: boolean;
  info: SystemInfo;
  onClose: () => void;
  onSaved: () => Promise<void>;
  onNotify: (msg: string) => void;
}

export function ModelsModal({ open, info, onClose, onSaved, onNotify }: ModelsModalProps) {
  const [fields, setFields] = useState<ModelFields | null>(null);
  const [showSecrets, setShowSecrets] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    api
      .getModelSettings()
      .then((res) => {
        setFields(res.fields);
        if (res.error) setError(res.error);
      })
      .catch((e) => setError((e as Error).message));
  }, [open]);

  function patch<K extends keyof ModelFields>(key: K, value: ModelFields[K]) {
    setFields((prev) => (prev ? { ...prev, [key]: value } : prev));
  }

  async function handleSave() {
    if (!fields) return;
    setSaving(true);
    setError(null);
    try {
      await api.saveModelSettings(fields);
      await onSaved();
      onNotify('已安全保存本机模型连接');
      onClose();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setSaving(false);
    }
  }

  const securityNote =
    info.platform === 'macos'
      ? '密钥由当前 macOS 登录钥匙串加密存储，磁盘配置文件不保存明文。'
      : '密钥由当前 Windows 账户 DPAPI 加密存储，磁盘配置文件不保存明文。';

  const isRelay = fields?.mode_connection !== info.mode_connections[0];

  return (
    <Modal
      open={open}
      title="批改连接与模型设置"
      subtitle={securityNote}
      widthClass="max-w-2xl"
      onClose={onClose}
      footer={
        <>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-300 bg-white px-4 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
          >
            取消
          </button>
          <button
            type="button"
            disabled={!fields || saving}
            onClick={() => void handleSave()}
            className="rounded-lg bg-[#0D9488] px-4 py-1.5 text-sm font-medium text-white hover:bg-[#0F766E] disabled:opacity-50"
          >
            {saving ? '保存中…' : '加密保存'}
          </button>
        </>
      }
    >
      {error && (
        <div className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-700">
          {error}
        </div>
      )}

      {!fields ? (
        <div className="py-12 text-center text-sm text-slate-400">正在读取本机连接配置…</div>
      ) : (
        <div className="space-y-5">
          <div className="flex items-center justify-between rounded-xl border border-teal-100 bg-teal-50/60 px-4 py-3 text-xs text-teal-900">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-4 w-4 text-teal-600" />
              <span>所有项目共用此本机连接；支持按换行或逗号填写多个 Key 自动轮换。</span>
            </div>
            <button
              type="button"
              onClick={() => setShowSecrets((v) => !v)}
              className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-teal-700 hover:bg-teal-100/70"
            >
              {showSecrets ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
              {showSecrets ? '隐藏密钥' : '显示密钥'}
            </button>
          </div>

          <div>
            <label className="mb-1.5 block text-sm font-medium text-slate-700">日常批改通道</label>
            <select
              value={fields.mode_connection}
              onChange={(e) => patch('mode_connection', e.target.value)}
              className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm outline-none focus:border-teal-500"
            >
              {info.mode_connections.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label className="mb-1.5 flex items-center gap-1.5 text-sm font-medium text-slate-700">
              <KeyRound className="h-3.5 w-3.5 text-slate-400" />
              百炼 API Key（DashScope）
            </label>
            {showSecrets ? (
              <textarea
                rows={2}
                value={fields.mode_flash_key}
                onChange={(e) => patch('mode_flash_key', e.target.value)}
                placeholder="sk-...（可填多个，换行分隔）"
                className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs outline-none focus:border-teal-500"
              />
            ) : (
              <input
                type="password"
                value={fields.mode_flash_key}
                onChange={(e) => patch('mode_flash_key', e.target.value)}
                placeholder="sk-..."
                className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs outline-none focus:border-teal-500"
              />
            )}
          </div>

          {isRelay && (
            <div className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4">
              <div>
                <label className="mb-1.5 block text-sm font-medium text-slate-700">自定义中转站地址</label>
                <input
                  type="text"
                  value={fields.mode_relay_url}
                  onChange={(e) => patch('mode_relay_url', e.target.value)}
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono text-xs outline-none focus:border-teal-500"
                />
              </div>
              <div>
                <label className="mb-1.5 block text-sm font-medium text-slate-700">自定义中转站 API Key</label>
                <input
                  type={showSecrets ? 'text' : 'password'}
                  value={fields.mode_relay_key}
                  onChange={(e) => patch('mode_relay_key', e.target.value)}
                  placeholder="sk-..."
                  className="w-full rounded-lg border border-slate-200 bg-white px-3 py-2 font-mono text-xs outline-none focus:border-teal-500"
                />
              </div>
            </div>
          )}

          <div className="grid grid-cols-3 gap-3 pt-1">
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-600">超时（秒）</label>
              <input
                type="text"
                value={fields.timeout_seconds}
                onChange={(e) => patch('timeout_seconds', e.target.value)}
                className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm outline-none focus:border-teal-500"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-600">并行度</label>
              <input
                type="text"
                value={fields.parallel_limit}
                onChange={(e) => patch('parallel_limit', e.target.value)}
                className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm outline-none focus:border-teal-500"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-slate-600">Token 预算上限</label>
              <input
                type="text"
                value={fields.token_limit}
                onChange={(e) => patch('token_limit', e.target.value)}
                className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm outline-none focus:border-teal-500"
              />
            </div>
          </div>
        </div>
      )}
    </Modal>
  );
}
