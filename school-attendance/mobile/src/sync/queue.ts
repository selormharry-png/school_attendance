import {
  ApiError,
  type ApiErrorKind,
  type KeyValueStore,
  type PendingRecord,
  type RejectedRecord,
  type SyncApi,
  type SyncResultItem,
  type TickKind,
} from './types';

/** Local calendar day of a moment, like "2026-10-14". A tick belongs to the day it was made. */
export function localDayKey(moment: Date | string): string {
  const d = typeof moment === 'string' ? new Date(moment) : moment;
  const month = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${month}-${day}`;
}

export interface FlushResult {
  /** Records the server answered for. */
  sent: number;
  created: number;
  duplicate: number;
  rejected: number;
  /** Records still waiting on this phone. */
  remaining: number;
  /** Set when the flush stopped early; the queue is untouched and will be retried. */
  error?: ApiErrorKind;
}

export interface QueueOptions {
  /** Separates one person's queue from another's on a shared phone. */
  userKey: string;
  uuid: () => string;
  now?: () => Date;
  batchSize?: number;
}

const MAX_REJECTED_KEPT = 200;
const FORMAT_VERSION = 1;

interface Stored<T> {
  v: number;
  items: T[];
}

function errorKind(error: unknown): ApiErrorKind {
  return error instanceof ApiError ? error.kind : 'server';
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : 'The server could not accept this record.';
}

/**
 * Attendance ticks waiting to reach the server.
 *
 * The rules that keep a tick from ever being lost:
 *  - A tick is written to storage before anything else happens to it.
 *  - It leaves storage only when the server says it is saved (or already has it),
 *    or says it can never be saved, in which case it moves to the rejected list
 *    where the teacher can see it.
 *  - Any network, auth or server error leaves everything exactly as it was.
 *  - Reads and writes of the stored lists go through one lock, so a tick added
 *    while a sync is running is never overwritten by that sync finishing.
 */
export class AttendanceQueue {
  private readonly pendingKey: string;
  private readonly rejectedKey: string;
  private readonly batchSize: number;
  private readonly now: () => Date;
  private lock: Promise<unknown> = Promise.resolve();
  private inFlight = new Set<string>();
  private running: Promise<FlushResult> | null = null;

  constructor(
    private readonly store: KeyValueStore,
    private readonly api: SyncApi,
    private readonly options: QueueOptions,
  ) {
    this.pendingKey = `queue:${options.userKey}`;
    this.rejectedKey = `rejected:${options.userKey}`;
    this.batchSize = options.batchSize ?? 100;
    this.now = options.now ?? (() => new Date());
  }

  // ------------------------------------------------------------- storage

  private exclusive<T>(work: () => Promise<T>): Promise<T> {
    const result = this.lock.then(work, work);
    this.lock = result.catch(() => undefined);
    return result;
  }

  private async load<T>(key: string): Promise<T[]> {
    const raw = await this.store.get(key);
    if (raw === null) return [];
    try {
      const parsed = JSON.parse(raw) as Stored<T>;
      if (parsed && Array.isArray(parsed.items)) return parsed.items;
    } catch {
      // fall through
    }
    // Unreadable data is set aside, never silently thrown away.
    await this.store.set(`${key}:unreadable:${this.now().getTime()}`, raw);
    await this.store.remove(key);
    return [];
  }

  private save<T>(key: string, items: T[]): Promise<void> {
    const body: Stored<T> = { v: FORMAT_VERSION, items };
    return this.store.set(key, JSON.stringify(body));
  }

  // ---------------------------------------------------------- reading

  pending(): Promise<PendingRecord[]> {
    return this.exclusive(() => this.load<PendingRecord>(this.pendingKey));
  }

  rejected(): Promise<RejectedRecord[]> {
    return this.exclusive(() => this.load<RejectedRecord>(this.rejectedKey));
  }

  // ---------------------------------------------------------- changing

  /**
   * Record a tick. Ticking the same student, kind and day again returns the tick
   * already waiting instead of adding a second one.
   */
  enqueue(input: { student_id: number; class_id: number; kind: TickKind }): Promise<{
    record: PendingRecord;
    added: boolean;
  }> {
    return this.exclusive(async () => {
      const items = await this.load<PendingRecord>(this.pendingKey);
      const moment = this.now();
      const today = localDayKey(moment);
      const existing = items.find(
        (r) =>
          r.student_id === input.student_id &&
          r.kind === input.kind &&
          localDayKey(r.occurred_at) === today,
      );
      if (existing) return { record: existing, added: false };
      const record: PendingRecord = {
        client_id: this.options.uuid(),
        student_id: input.student_id,
        class_id: input.class_id,
        kind: input.kind,
        occurred_at: moment.toISOString(),
        source: 'tick',
      };
      items.push(record);
      await this.save(this.pendingKey, items);
      return { record, added: true };
    });
  }

  /**
   * Take back a tick that has not been sent yet.
   * "in_flight" means it is being uploaded right now and can no longer be undone.
   */
  remove(clientId: string): Promise<'removed' | 'not_found' | 'in_flight'> {
    return this.exclusive(async () => {
      if (this.inFlight.has(clientId)) return 'in_flight';
      const items = await this.load<PendingRecord>(this.pendingKey);
      const kept = items.filter((r) => r.client_id !== clientId);
      if (kept.length === items.length) return 'not_found';
      await this.save(this.pendingKey, kept);
      return 'removed';
    });
  }

  dismissRejected(clientId: string): Promise<void> {
    return this.exclusive(async () => {
      const items = await this.load<RejectedRecord>(this.rejectedKey);
      await this.save(
        this.rejectedKey,
        items.filter((r) => r.record.client_id !== clientId),
      );
    });
  }

  // ---------------------------------------------------------- syncing

  /** Send everything waiting. Several callers at once share one run. */
  flush(): Promise<FlushResult> {
    if (!this.running) {
      this.running = this.run().finally(() => {
        this.running = null;
      });
    }
    return this.running;
  }

  private async run(): Promise<FlushResult> {
    const total: FlushResult = { sent: 0, created: 0, duplicate: 0, rejected: 0, remaining: 0 };
    for (;;) {
      const batch = (await this.pending()).slice(0, this.batchSize);
      if (batch.length === 0) break;

      for (const r of batch) this.inFlight.add(r.client_id);
      let outcome: { results: SyncResultItem[]; error?: ApiErrorKind };
      try {
        outcome = await this.send(batch);
        const answered = await this.apply(outcome.results, total);
        if (outcome.error) {
          total.error = outcome.error;
          break;
        }
        if (answered === 0) {
          // The server answered but named none of our records. Stop rather than loop forever.
          total.error = 'server';
          break;
        }
      } finally {
        for (const r of batch) this.inFlight.delete(r.client_id);
      }
    }
    total.remaining = (await this.pending()).length;
    return total;
  }

  /** Upload a batch. If the server refuses the whole request as invalid, find the bad record. */
  private async send(
    batch: PendingRecord[],
  ): Promise<{ results: SyncResultItem[]; error?: ApiErrorKind }> {
    try {
      return { results: await this.api.sync(batch) };
    } catch (error) {
      const kind = errorKind(error);
      if (kind !== 'client') return { results: [], error: kind };
      if (batch.length === 1) {
        return {
          results: [
            { client_id: batch[0].client_id, status: 'rejected', reason: errorMessage(error) },
          ],
        };
      }
      const results: SyncResultItem[] = [];
      for (const record of batch) {
        const one = await this.send([record]);
        results.push(...one.results);
        if (one.error) return { results, error: one.error };
      }
      return { results };
    }
  }

  /** Remove what the server answered for. Returns how many of our records it named. */
  private apply(results: SyncResultItem[], total: FlushResult): Promise<number> {
    return this.exclusive(async () => {
      if (results.length === 0) return 0;
      const answers = new Map(results.map((r) => [r.client_id.toLowerCase(), r]));
      const items = await this.load<PendingRecord>(this.pendingKey);
      const rejected = await this.load<RejectedRecord>(this.rejectedKey);
      const kept: PendingRecord[] = [];
      let answered = 0;
      for (const record of items) {
        const answer = answers.get(record.client_id.toLowerCase());
        if (!answer) {
          kept.push(record);
          continue;
        }
        answered += 1;
        total.sent += 1;
        if (answer.status === 'created') total.created += 1;
        else if (answer.status === 'duplicate') total.duplicate += 1;
        else {
          total.rejected += 1;
          // The rejected list is written before the pending list. If the app is killed
          // in between, the record is sent again and must not be listed twice.
          if (!rejected.some((r) => r.record.client_id === record.client_id)) {
            rejected.push({
              record,
              reason: answer.reason || 'The school could not accept this record.',
              rejected_at: this.now().toISOString(),
            });
          }
        }
      }
      await this.save(this.rejectedKey, rejected.slice(-MAX_REJECTED_KEPT));
      await this.save(this.pendingKey, kept);
      return answered;
    });
  }
}
