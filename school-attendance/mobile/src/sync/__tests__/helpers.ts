import { ApiError, type KeyValueStore, type PendingRecord, type SyncApi, type SyncResultItem } from '../types';

export class MemoryStore implements KeyValueStore {
  data = new Map<string, string>();
  async get(key: string) {
    return this.data.get(key) ?? null;
  }
  async set(key: string, value: string) {
    this.data.set(key, value);
  }
  async remove(key: string) {
    this.data.delete(key);
  }
}

export function counter(prefix = 'id') {
  let n = 0;
  return () => `${prefix}-${String(++n).padStart(4, '0')}`;
}

/** A pretend school server that behaves like the real one: it remembers client_ids. */
export class FakeServer implements SyncApi {
  saved = new Map<string, PendingRecord>();
  calls: PendingRecord[][] = [];
  /** Make the next calls fail with this error (then succeed again). */
  failNext: ApiError[] = [];
  /** Records with these ids are refused by the server's own rules. */
  refuse = new Map<string, string>();
  /** Reject whole requests that contain one of these ids, like a 422. */
  poison = new Set<string>();
  /** When set, sync() waits for it, so a test can act while an upload is in flight. */
  gate: Promise<void> | null = null;
  /** Pretend the response was lost AFTER the server saved the records. */
  loseResponses = 0;

  async sync(records: PendingRecord[]): Promise<SyncResultItem[]> {
    this.calls.push(records);
    if (this.gate) await this.gate;
    const failure = this.failNext.shift();
    if (failure) throw failure;
    if (records.some((r) => this.poison.has(r.client_id))) {
      throw new ApiError('client', 'Invalid record.', 422);
    }
    const results: SyncResultItem[] = records.map((r) => {
      const why = this.refuse.get(r.client_id);
      if (why) return { client_id: r.client_id, status: 'rejected' as const, reason: why };
      if (this.saved.has(r.client_id)) return { client_id: r.client_id, status: 'duplicate' as const };
      this.saved.set(r.client_id, r);
      return { client_id: r.client_id, status: 'created' as const };
    });
    if (this.loseResponses > 0) {
      this.loseResponses -= 1;
      throw new ApiError('network', 'Could not reach the school.');
    }
    return results;
  }
}

export const networkError = () => new ApiError('network', 'Could not reach the school.');
export const authError = () => new ApiError('auth', 'Expired.', 401);
export const serverError = () => new ApiError('server', 'Busy.', 503);

export function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((r) => (resolve = r));
  return { promise, resolve };
}

export function sampleRecord(n: number, extra: Partial<PendingRecord> = {}): PendingRecord {
  return {
    client_id: `rec-${String(n).padStart(4, '0')}`,
    student_id: n,
    class_id: 1,
    kind: 'in',
    occurred_at: new Date().toISOString(),
    source: 'tick',
    ...extra,
  };
}
