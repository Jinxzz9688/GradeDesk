export interface RosterInput {
  id?: string;
  number?: string;
  name: string;
}

export interface DedupedRoster<T extends RosterInput> {
  students: T[];
  removed: number;
}

export function normalizeRosterName(value: string): string {
  return value.normalize('NFKC').replace(/\s+/gu, '').toLocaleLowerCase();
}

function normalizeStudentNumber(value: string): string {
  return value.normalize('NFKC').trim().toLocaleLowerCase();
}

export function dedupeRoster<T extends RosterInput>(rows: T[]): DedupedRoster<T> {
  const students: T[] = [];
  let removed = 0;

  for (const row of rows) {
    const name = row.name.trim();
    const key = normalizeRosterName(name);
    if (!key) {
      students.push(row);
      continue;
    }

    const number = row.number?.trim() ?? '';
    const existingIndex = students.findIndex((existing) => {
      if (normalizeRosterName(existing.name) !== key) return false;
      const existingNumber = existing.number?.trim() ?? '';
      return !existingNumber || !number || normalizeStudentNumber(existingNumber) === normalizeStudentNumber(number);
    });
    if (existingIndex < 0) {
      students.push({ ...row, name });
      continue;
    }

    const existing = students[existingIndex];
    if (!existing.number?.trim() && number) {
      students[existingIndex] = { ...existing, number, name: existing.name.trim() };
    }
    removed += 1;
  }

  return { students, removed };
}

export function parsePastedNames(value: string): string[] {
  return value
    .split(/[\s,，、;；]+/u)
    .map((name) => name.trim())
    .filter(Boolean);
}

export function appendPastedNames<T extends RosterInput>(rows: T[], value: string) {
  const names = parsePastedNames(value);
  const initial = dedupeRoster(rows);
  const result = dedupeRoster([...initial.students, ...names.map((name) => ({ id: '', number: '', name }) as T)]);
  const added = result.students.length - initial.students.length;
  return { students: result.students, added, skipped: names.length - added, removedExisting: initial.removed };
}
