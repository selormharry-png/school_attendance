import { describe, expect, it } from 'vitest';
import { loadRosters, loadServerDay, saveRosters, saveServerDay } from '../cache';
import { buildMarks, markKey } from '../marks';
import { localDayKey } from '../queue';
import type { ServerRecord } from '../types';
import { MemoryStore, sampleRecord } from './helpers';

const today = localDayKey(new Date());
const server = (student_id: number, kind: 'in' | 'out', at: string, id = 1): ServerRecord => ({
  id, student_id, class_id: 1, kind, occurred_at: at, source: 'tick',
});

describe('what shows beside each student', () => {
  it('ticks waiting on the phone show as queued', () => {
    const marks = buildMarks([sampleRecord(7)], [], 1, today);
    expect(marks.get(markKey(7, 'in'))).toMatchObject({ status: 'queued', clientId: 'rec-0007' });
    expect(marks.get(markKey(7, 'out'))).toBeUndefined();
  });

  it('ticks the school already has show as saved, and win over queued ones', () => {
    const at = new Date().toISOString();
    const marks = buildMarks([sampleRecord(7)], [server(7, 'in', at)], 1, today);
    expect(marks.get(markKey(7, 'in'))).toMatchObject({ status: 'saved', at });
  });

  it('shows ticks made on another phone', () => {
    const marks = buildMarks([], [server(9, 'out', new Date().toISOString())], 1, today);
    expect(marks.get(markKey(9, 'out'))?.status).toBe('saved');
  });

  it('uses the earliest of several saved ticks', () => {
    const marks = buildMarks([], [server(7, 'in', '2026-10-14T08:10:00.000Z', 2), server(7, 'in', '2026-10-14T07:40:00.000Z', 1)], 1, today);
    expect(marks.get(markKey(7, 'in'))?.at).toBe('2026-10-14T07:40:00.000Z');
  });

  it('ignores other classes and other days', () => {
    const otherClass = sampleRecord(7, { class_id: 2 });
    const yesterday = sampleRecord(8, { occurred_at: new Date(Date.now() - 2 * 86_400_000).toISOString() });
    expect(buildMarks([otherClass, yesterday], [], 1, today).size).toBe(0);
  });
});

describe('what the phone remembers for offline use', () => {
  it('keeps the classes and students', async () => {
    const store = new MemoryStore();
    const classes = [{ id: 1, name: 'Basic 4A', students: [{ id: 1, full_name: 'Kofi', admission_no: 'A-1' }] }];
    await saveRosters(store, 'u', classes);
    expect((await loadRosters(store, 'u'))?.classes).toEqual(classes);
    expect(await loadRosters(store, 'someone-else')).toBeNull();
  });

  it('forgets yesterday\'s ticks but keeps today\'s', async () => {
    const store = new MemoryStore();
    const records = [server(1, 'in', new Date().toISOString())];
    await saveServerDay(store, 'u', 1, records, new Date(2026, 9, 14, 9, 0));
    expect(await loadServerDay(store, 'u', 1, new Date(2026, 9, 14, 15, 0))).toEqual(records);
    expect(await loadServerDay(store, 'u', 1, new Date(2026, 9, 15, 8, 0))).toEqual([]);
  });

  it('damaged cache data is treated as empty, not as a crash', async () => {
    const store = new MemoryStore();
    store.data.set('rosters:u', 'garbage');
    store.data.set('day:u:1', '{');
    expect(await loadRosters(store, 'u')).toBeNull();
    expect(await loadServerDay(store, 'u', 1)).toEqual([]);
  });
});
