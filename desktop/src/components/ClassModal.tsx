import { useEffect, useState } from 'react';
import { Archive, ArchiveRestore, FileSpreadsheet, Plus, Trash2, UserPlus } from 'lucide-react';
import { api, pickOpenFile } from '../api';
import type { Classroom, Student } from '../types';
import { Modal } from './Modal';

interface ClassModalProps {
  open: boolean;
  onClose: () => void;
  onUpdated: () => Promise<void>;
  onNotify: (msg: string) => void;
}

export function ClassModal({ open, onClose, onUpdated, onNotify }: ClassModalProps) {
  const [classes, setClasses] = useState<Classroom[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [newClassName, setNewClassName] = useState('');
  const [renameText, setRenameText] = useState('');
  const [students, setStudents] = useState<Student[]>([]);
  const [dirtyStudents, setDirtyStudents] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const selected = classes.find((c) => c.id === selectedId) ?? null;

  async function refresh(keepId?: string) {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listClasses(true);
      setClasses(res.items);
      const nextId = keepId && res.items.some((c) => c.id === keepId) ? keepId : (res.items[0]?.id ?? '');
      setSelectedId(nextId);
      const cur = res.items.find((c) => c.id === nextId);
      setRenameText(cur?.name ?? '');
      setStudents(cur ? cur.students.map((s) => ({ ...s })) : []);
      setDirtyStudents(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (open) void refresh(selectedId);
  }, [open]);

  function selectClass(item: Classroom) {
    setSelectedId(item.id);
    setRenameText(item.name);
    setStudents(item.students.map((s) => ({ ...s })));
    setDirtyStudents(false);
    setError(null);
  }

  async function handleCreate() {
    if (!newClassName.trim()) return;
    setError(null);
    try {
      const res = await api.createClass(newClassName.trim());
      setNewClassName('');
      await refresh(res.id);
      await onUpdated();
      onNotify('已创建新班级');
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function handleRename() {
    if (!selected || !renameText.trim() || renameText.trim() === selected.name) return;
    setError(null);
    try {
      await api.renameClass(selected.id, renameText.trim());
      await refresh(selected.id);
      await onUpdated();
      onNotify('已更新班级名称');
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function handleToggleArchive() {
    if (!selected) return;
    setError(null);
    try {
      await api.archiveClass(selected.id, !selected.archived);
      await refresh(selected.id);
      await onUpdated();
      onNotify(selected.archived ? '已恢复班级' : '已归档班级');
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function handleImportRoster() {
    if (!selected) return;
    const path = await pickOpenFile('选择名单 Excel 或 CSV', ['xlsx', 'csv']);
    if (!path) return;
    setError(null);
    try {
      const res = await api.importRoster(selected.id, path);
      await refresh(selected.id);
      await onUpdated();
      onNotify(`已从「${res.sheet}」导入 ${res.count} 名学生`);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function handleSaveStudents() {
    if (!selected) return;
    setError(null);
    try {
      await api.updateStudents(selected.id, students);
      await refresh(selected.id);
      await onUpdated();
      onNotify('已保存学生名单');
    } catch (e) {
      setError((e as Error).message);
    }
  }

  function addRow() {
    setStudents((prev) => [...prev, { id: '', number: '', name: '' }]);
    setDirtyStudents(true);
  }

  function updateRow(idx: number, field: 'number' | 'name', value: string) {
    setStudents((prev) => prev.map((row, i) => (i === idx ? { ...row, [field]: value } : row)));
    setDirtyStudents(true);
  }

  function removeRow(idx: number) {
    setStudents((prev) => prev.filter((_, i) => i !== idx));
    setDirtyStudents(true);
  }

  return (
    <Modal
      open={open}
      title="班级与花名册管理"
      subtitle="数据保存在本机 classrooms.sqlite3，可从 Excel (.xlsx) 或 CSV 直接导入。"
      widthClass="max-w-4xl"
      onClose={onClose}
      footer={
        <button
          type="button"
          onClick={onClose}
          className="rounded-lg border border-slate-300 bg-white px-4 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          关闭
        </button>
      }
    >
      {error && (
        <div className="mb-4 rounded-lg border border-red-200 bg-red-50 px-3.5 py-2.5 text-sm text-red-700">
          {error}
        </div>
      )}

      <div className="grid min-h-[420px] grid-cols-12 gap-5">
        {/* Left: Class list */}
        <div className="col-span-4 flex flex-col rounded-xl border border-slate-200 bg-slate-50/70 p-3">
          <div className="flex gap-1.5">
            <input
              type="text"
              value={newClassName}
              onChange={(e) => setNewClassName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void handleCreate();
              }}
              placeholder="新建班级，如 五年级2班"
              className="min-w-0 flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-sm outline-none focus:border-teal-500"
            />
            <button
              type="button"
              onClick={() => void handleCreate()}
              className="inline-flex items-center justify-center rounded-lg bg-[#0D9488] px-2.5 py-1.5 text-white hover:bg-[#0F766E]"
              title="新建班级"
            >
              <Plus className="h-4 w-4" />
            </button>
          </div>

          <div className="mt-3 flex-1 space-y-1 overflow-y-auto">
            {loading && classes.length === 0 ? (
              <p className="py-8 text-center text-xs text-slate-400">正在加载…</p>
            ) : classes.length === 0 ? (
              <p className="py-8 text-center text-xs text-slate-400">尚未创建班级</p>
            ) : (
              classes.map((c) => (
                <button
                  key={c.id}
                  type="button"
                  onClick={() => selectClass(c)}
                  className={`flex w-full items-center justify-between rounded-lg px-3 py-2 text-left text-sm transition ${
                    c.id === selectedId
                      ? 'bg-[#0E232B] font-medium text-white'
                      : 'text-slate-700 hover:bg-white'
                  }`}
                >
                  <span className="truncate">
                    {c.name}
                    {c.archived ? '（已归档）' : ''}
                  </span>
                  <span
                    className={`ml-2 shrink-0 text-xs ${
                      c.id === selectedId ? 'text-teal-300' : 'text-slate-400'
                    }`}
                  >
                    {c.students.length}人
                  </span>
                </button>
              ))
            )}
          </div>
        </div>

        {/* Right: Roster editor */}
        <div className="col-span-8 flex flex-col">
          {!selected ? (
            <div className="flex flex-1 items-center justify-center rounded-xl border border-dashed border-slate-200 text-sm text-slate-400">
              在左侧新建或选择一个班级以管理花名册
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center justify-between gap-2 pb-3">
                <div className="flex items-center gap-2">
                  <input
                    type="text"
                    value={renameText}
                    onChange={(e) => setRenameText(e.target.value)}
                    disabled={Boolean(selected.archived)}
                    className="w-44 rounded-lg border border-slate-200 px-2.5 py-1.5 text-sm font-medium outline-none focus:border-teal-500 disabled:bg-slate-100"
                  />
                  {!selected.archived && renameText.trim() !== selected.name && (
                    <button
                      type="button"
                      onClick={() => void handleRename()}
                      className="rounded-lg bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-slate-700"
                    >
                      保存名称
                    </button>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  {!selected.archived && (
                    <>
                      <button
                        type="button"
                        onClick={() => void handleImportRoster()}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        <FileSpreadsheet className="h-3.5 w-3.5 text-teal-600" />
                        导入 Excel / CSV
                      </button>
                      <button
                        type="button"
                        onClick={addRow}
                        className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                      >
                        <UserPlus className="h-3.5 w-3.5" />
                        加一行
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    onClick={() => void handleToggleArchive()}
                    className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
                  >
                    {selected.archived ? (
                      <>
                        <ArchiveRestore className="h-3.5 w-3.5" />
                        恢复
                      </>
                    ) : (
                      <>
                        <Archive className="h-3.5 w-3.5" />
                        归档
                      </>
                    )}
                  </button>
                </div>
              </div>

              <div className="flex-1 overflow-y-auto rounded-xl border border-slate-200">
                <table className="w-full border-collapse text-sm">
                  <thead className="sticky top-0 bg-slate-50 text-left text-xs text-slate-500">
                    <tr>
                      <th className="w-28 border-b border-slate-200 px-3 py-2 font-medium">学号</th>
                      <th className="border-b border-slate-200 px-3 py-2 font-medium">姓名</th>
                      <th className="w-14 border-b border-slate-200 px-2 py-2" />
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {students.length === 0 ? (
                      <tr>
                        <td colSpan={3} className="px-4 py-10 text-center text-xs text-slate-400">
                          名单为空，可点击上方「导入 Excel / CSV」或「加一行」
                        </td>
                      </tr>
                    ) : (
                      students.map((s, idx) => (
                        <tr key={s.id || `new-${idx}`} className="hover:bg-slate-50/70">
                          <td className="px-3 py-1.5">
                            <input
                              type="text"
                              disabled={Boolean(selected.archived)}
                              value={s.number}
                              onChange={(e) => updateRow(idx, 'number', e.target.value)}
                              placeholder="可选"
                              className="w-full rounded border border-transparent bg-transparent px-1.5 py-1 font-mono text-xs outline-none focus:border-teal-400 focus:bg-white"
                            />
                          </td>
                          <td className="px-3 py-1.5">
                            <input
                              type="text"
                              disabled={Boolean(selected.archived)}
                              value={s.name}
                              onChange={(e) => updateRow(idx, 'name', e.target.value)}
                              placeholder="输入姓名"
                              className="w-full rounded border border-transparent bg-transparent px-1.5 py-1 text-sm outline-none focus:border-teal-400 focus:bg-white"
                            />
                          </td>
                          <td className="px-2 py-1.5 text-center">
                            {!selected.archived && (
                              <button
                                type="button"
                                onClick={() => removeRow(idx)}
                                className="rounded p-1 text-slate-400 hover:bg-red-50 hover:text-red-600"
                                title="删除"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            )}
                          </td>
                        </tr>
                      ))
                    )}
                  </tbody>
                </table>
              </div>

              {!selected.archived && dirtyStudents && (
                <div className="mt-3 flex items-center justify-between rounded-lg bg-amber-50 px-3.5 py-2 text-xs text-amber-800">
                  <span>名单有未保存修改</span>
                  <button
                    type="button"
                    onClick={() => void handleSaveStudents()}
                    className="rounded-md bg-[#0D9488] px-3 py-1 font-medium text-white hover:bg-[#0F766E]"
                  >
                    保存名单
                  </button>
                </div>
              )}
            </>
          )}
        </div>
      </div>
    </Modal>
  );
}
