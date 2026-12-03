import { localDayKey } from './queue';
import type { PendingRecord, ServerRecord, TickKind } from './types';

export interface Mark {
  /** queued: on this phone, not yet at the school. saved: the school has it. */
  status: 'queued' | 'saved';
  at: string;
  clientId?: string;
}

export const markKey = (studentId: number, kind: TickKind) => `${studentId}:${kind}`;

/**
 * What to show beside each student for one class today.
 * A tick the school already has wins over one still waiting on this phone.
 */
export function buildMarks(
  pending: PendingRecord[],
  server: ServerRecord[],
  classId: number,
  today: string,
): Map<string, Mark> {
  const marks = new Map<string, Mark>();

  for (const r of pending) {
    if (r.class_id !== classId || localDayKey(r.occurred_at) !== today) continue;
    marks.set(markKey(r.student_id, r.kind), {
      status: 'queued',
      at: r.occurred_at,
      clientId: r.client_id,
    });
  }

  const earliest = new Map<string, ServerRecord>();
  for (const r of server) {
    const key = markKey(r.student_id, r.kind);
    const seen = earliest.get(key);
    if (!seen || r.occurred_at < seen.occurred_at) earliest.set(key, r);
  }
  for (const [key, r] of earliest) marks.set(key, { status: 'saved', at: r.occurred_at });

  return marks;
}
