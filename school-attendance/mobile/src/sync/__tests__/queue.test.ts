import { describe, expect, it } from 'vitest';
import { AttendanceQueue, localDayKey } from '../queue';
import {
  FakeServer, MemoryStore, authError, counter, deferred, networkError, sampleRecord, serverError,
} from './helpers';

function setup(opts: { batchSize?: number; now?: () => Date; userKey?: string; store?: MemoryStore; server?: FakeServer } = {}) {
  const store = opts.store ?? new MemoryStore();
  const server = opts.server ?? new FakeServer();
  const queue = new AttendanceQueue(store, server, {
    userKey: opts.userKey ?? 'teacher@school.test',
    uuid: counter('tick'),
    batchSize: opts.batchSize,
    now: opts.now,
  });
  return { store, server, queue };
}

const tick = (student_id: number, kind: 'in' | 'out' = 'in') => ({ student_id, class_id: 1, kind });

describe('recording ticks', () => {
  it('stores a tick with an id and the moment it was made', async () => {
    const at = new Date('2026-10-14T07:45:12.000Z');
    const { queue } = setup({ now: () => at });
    const { record, added } = await queue.enqueue(tick(7));
    expect(added).toBe(true);
    expect(record).toMatchObject({ student_id: 7, class_id: 1, kind: 'in', source: 'tick', occurred_at: '2026-10-14T07:45:12.000Z' });
    expect(record.client_id).toBe('tick-0001');
    expect(await queue.pending()).toEqual([record]);
  });

  it('ticking the same student, kind and day twice keeps one tick', async () => {
    const { queue } = setup();
    const first = await queue.enqueue(tick(7));
    const again = await queue.enqueue(tick(7));
    expect(again.added).toBe(false);
    expect(again.record.client_id).toBe(first.record.client_id);
    await queue.enqueue(tick(7, 'out'));
    await queue.enqueue(tick(8));
    expect(await queue.pending()).toHaveLength(3);
  });

  it('a new day starts fresh', async () => {
    let now = new Date(2026, 9, 14, 8, 0);
    const { queue } = setup({ now: () => now });
    await queue.enqueue(tick(7));
    now = new Date(2026, 9, 15, 8, 0);
    expect((await queue.enqueue(tick(7))).added).toBe(true);
  });

  it('survives the app being closed: a new queue on the same storage sees the ticks', async () => {
    const { store, queue } = setup();
    await queue.enqueue(tick(7));
    const reopened = setup({ store }).queue;
    expect(await reopened.pending()).toHaveLength(1);
  });

  it('keeps each person\'s ticks apart on a shared phone', async () => {
    const store = new MemoryStore();
    const a = setup({ store, userKey: 'a@school.test' }).queue;
    const b = setup({ store, userKey: 'b@school.test' }).queue;
    await a.enqueue(tick(1));
    expect(await b.pending()).toEqual([]);
  });

  it('an unsent tick can be taken back; an unknown one cannot', async () => {
    const { queue } = setup();
    const { record } = await queue.enqueue(tick(7));
    expect(await queue.remove(record.client_id)).toBe('removed');
    expect(await queue.pending()).toEqual([]);
    expect(await queue.remove(record.client_id)).toBe('not_found');
  });

  it('localDayKey uses the phone\'s own calendar day', () => {
    expect(localDayKey(new Date(2026, 0, 5, 23, 59))).toBe('2026-01-05');
    expect(localDayKey(new Date(2026, 0, 6, 0, 1))).toBe('2026-01-06');
  });
});

describe('sending ticks', () => {
  it('sends everything and empties the queue', async () => {
    const { queue, server } = setup();
    await queue.enqueue(tick(1));
    await queue.enqueue(tick(2, 'out'));
    const result = await queue.flush();
    expect(result).toMatchObject({ sent: 2, created: 2, duplicate: 0, rejected: 0, remaining: 0 });
    expect(result.error).toBeUndefined();
    expect(server.saved.size).toBe(2);
    expect(await queue.pending()).toEqual([]);
  });

  it('an empty queue makes no request', async () => {
    const { queue, server } = setup();
    expect(await queue.flush()).toMatchObject({ sent: 0, remaining: 0 });
    expect(server.calls).toHaveLength(0);
  });

  it('with no connection nothing is lost, and the retry sends the very same ticks', async () => {
    const { queue, server } = setup();
    const { record } = await queue.enqueue(tick(1));
    server.failNext = [networkError()];
    const failed = await queue.flush();
    expect(failed).toMatchObject({ sent: 0, remaining: 1, error: 'network' });
    expect(await queue.pending()).toEqual([record]);
    const ok = await queue.flush();
    expect(ok).toMatchObject({ created: 1, remaining: 0 });
    expect([...server.saved.keys()]).toEqual([record.client_id]);
  });

  it('server errors and expired sign-ins also leave everything in place', async () => {
    const { queue, server } = setup();
    await queue.enqueue(tick(1));
    server.failNext = [serverError(), authError()];
    expect((await queue.flush()).error).toBe('server');
    expect((await queue.flush()).error).toBe('auth');
    expect(await queue.pending()).toHaveLength(1);
    expect((await queue.flush()).created).toBe(1);
  });

  it('a lost response is harmless: the school already has the tick and says so', async () => {
    const { queue, server } = setup();
    await queue.enqueue(tick(1));
    server.loseResponses = 1; // saved on the server, but the phone never heard back
    expect((await queue.flush()).error).toBe('network');
    expect(server.saved.size).toBe(1);
    const retry = await queue.flush();
    expect(retry).toMatchObject({ duplicate: 1, created: 0, remaining: 0 });
    expect(server.saved.size).toBe(1);
  });

  it('a tick the school refuses is kept where the teacher can see it, not dropped', async () => {
    const { queue, server } = setup();
    const good = await queue.enqueue(tick(1));
    const bad = await queue.enqueue(tick(2));
    server.refuse.set(bad.record.client_id, 'You are not assigned to this class.');
    const result = await queue.flush();
    expect(result).toMatchObject({ created: 1, rejected: 1, remaining: 0 });
    const rejected = await queue.rejected();
    expect(rejected).toHaveLength(1);
    expect(rejected[0].reason).toBe('You are not assigned to this class.');
    expect(rejected[0].record.client_id).toBe(bad.record.client_id);
    expect(server.saved.has(good.record.client_id)).toBe(true);
    await queue.dismissRejected(bad.record.client_id);
    expect(await queue.rejected()).toEqual([]);
  });

  it('sends large queues in batches', async () => {
    const { queue, server } = setup({ batchSize: 100 });
    for (let i = 1; i <= 250; i++) await queue.enqueue(tick(i));
    const result = await queue.flush();
    expect(result).toMatchObject({ created: 250, remaining: 0 });
    expect(server.calls.map((c) => c.length)).toEqual([100, 100, 50]);
  });

  it('keeps the progress already made when a later batch fails', async () => {
    const { queue, server } = setup({ batchSize: 2 });
    for (let i = 1; i <= 5; i++) await queue.enqueue(tick(i));
    let calls = 0;
    const original = server.sync.bind(server);
    server.sync = async (records) => {
      calls += 1;
      if (calls === 2) throw networkError();
      return original(records);
    };
    const result = await queue.flush();
    expect(result).toMatchObject({ created: 2, remaining: 3, error: 'network' });
    expect(server.saved.size).toBe(2);
  });

  it('one invalid record cannot block the rest of the queue', async () => {
    const { queue, server } = setup();
    const ids: string[] = [];
    for (let i = 1; i <= 4; i++) ids.push((await queue.enqueue(tick(i))).record.client_id);
    server.poison.add(ids[1]); // the server answers 422 to any request containing this one
    const result = await queue.flush();
    expect(result).toMatchObject({ created: 3, rejected: 1, remaining: 0 });
    expect((await queue.rejected()).map((r) => r.record.client_id)).toEqual([ids[1]]);
    expect(server.saved.size).toBe(3);
  });

  it('does not loop forever if the server answers without naming our records', async () => {
    const { queue, server } = setup();
    await queue.enqueue(tick(1));
    server.sync = async () => [];
    const result = await queue.flush();
    expect(result.error).toBe('server');
    expect(result.remaining).toBe(1);
  });

  it('matches answers to ticks regardless of upper or lower case ids', async () => {
    const { queue, server } = setup();
    await queue.enqueue(tick(1));
    server.sync = async (records) => records.map((r) => ({ client_id: r.client_id.toUpperCase(), status: 'created' as const }));
    expect((await queue.flush()).remaining).toBe(0);
  });
});

describe('ticks made while a sync is running', () => {
  it('a tick added during an upload is never lost, and nothing is sent twice', async () => {
    const { queue, server } = setup();
    const first = await queue.enqueue(tick(1));
    const gate = deferred();
    server.gate = gate.promise;
    const flushing = queue.flush();
    await new Promise((r) => setTimeout(r, 5)); // let the upload start and wait at the gate
    const late = await queue.enqueue(tick(2));
    gate.resolve();
    const result = await flushing;
    // The run notices the late tick and sends it too, in a second request of its own.
    expect(result).toMatchObject({ created: 2, remaining: 0 });
    expect(server.calls.map((c) => c.map((r) => r.client_id))).toEqual([
      [first.record.client_id],
      [late.record.client_id],
    ]);
    expect(await queue.pending()).toEqual([]);
    expect(server.saved.size).toBe(2);
  });

  it('a tick that is being uploaded can no longer be taken back', async () => {
    const { queue, server } = setup();
    const { record } = await queue.enqueue(tick(1));
    const gate = deferred();
    server.gate = gate.promise;
    const flushing = queue.flush();
    await new Promise((r) => setTimeout(r, 5));
    expect(await queue.remove(record.client_id)).toBe('in_flight');
    gate.resolve();
    await flushing;
    expect(server.saved.size).toBe(1);
  });

  it('two callers asking to sync at once cause one upload', async () => {
    const { queue, server } = setup();
    await queue.enqueue(tick(1));
    const [a, b] = await Promise.all([queue.flush(), queue.flush()]);
    expect(server.calls).toHaveLength(1);
    expect(a).toBe(b);
  });
});

describe('damaged storage', () => {
  it('unreadable data is set aside instead of being deleted, and the queue still works', async () => {
    const store = new MemoryStore();
    store.data.set('queue:teacher@school.test', '{this is not json');
    const { queue } = setup({ store });
    expect(await queue.pending()).toEqual([]);
    const kept = [...store.data.entries()].find(([k]) => k.includes(':unreadable:'));
    expect(kept?.[1]).toBe('{this is not json');
    expect((await queue.enqueue(tick(1))).added).toBe(true);
  });
});

describe('sample', () => {
  it('records have the shape the server expects', () => {
    expect(Object.keys(sampleRecord(1)).sort()).toEqual(['class_id', 'client_id', 'kind', 'occurred_at', 'source', 'student_id']);
  });
});
