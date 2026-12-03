import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AttendanceQueue, type FlushResult } from '../queue';
import { SyncService } from '../service';
import { FakeServer, MemoryStore, authError, counter, networkError, serverError } from './helpers';
import { ApiError } from '../types';

function build() {
  const store = new MemoryStore();
  const server = new FakeServer();
  const queue = new AttendanceQueue(store, server, { userKey: 'u', uuid: counter('t') });
  const hooks = { connectivity: (_: boolean) => {}, foreground: () => {}, offConn: false, offFg: false };
  const synced: FlushResult[] = [];
  const service = new SyncService({
    queue,
    watchConnectivity: (cb) => {
      hooks.connectivity = cb;
      return () => (hooks.offConn = true);
    },
    watchForeground: (cb) => {
      hooks.foreground = cb;
      return () => (hooks.offFg = true);
    },
    onSynced: (r) => synced.push(r),
  });
  const tick = (student_id: number) => queue.enqueue({ student_id, class_id: 1, kind: 'in' });
  return { store, server, queue, service, hooks, synced, tick };
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

describe('when it sends', () => {
  it('sends ticks left over from last time soon after the app opens', async () => {
    const { service, server, tick, synced } = build();
    await tick(1);
    await service.start();
    expect(server.calls).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(900);
    expect(server.calls).toHaveLength(1);
    expect(service.getState()).toMatchObject({ pending: 0, syncing: false, lastError: null, online: true });
    expect(synced).toHaveLength(1);
    service.stop();
  });

  it('sends shortly after a new tick', async () => {
    const { service, server, tick } = build();
    await service.start();
    await tick(1);
    await service.changed();
    expect(service.getState().pending).toBe(1);
    await vi.advanceTimersByTimeAsync(900);
    expect(server.saved.size).toBe(1);
    expect(service.getState().pending).toBe(0);
    service.stop();
  });

  it('does nothing when there is nothing to send', async () => {
    const { service, server } = build();
    await service.start();
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(server.calls).toHaveLength(0);
    service.stop();
  });

  it('sends when the app returns to the foreground', async () => {
    const { service, server, tick, hooks } = build();
    await tick(1);
    server.failNext = [networkError()];
    await service.start();
    await vi.advanceTimersByTimeAsync(900); // fails
    expect(server.calls).toHaveLength(1);
    hooks.foreground();
    await vi.advanceTimersByTimeAsync(900);
    expect(server.calls).toHaveLength(2);
    expect(service.getState().pending).toBe(0);
    service.stop();
  });
});

describe('when the connection is poor', () => {
  it('retries after 5s, 10s, 20s and then succeeds', async () => {
    const { service, server, tick } = build();
    server.failNext = [networkError(), serverError(), networkError()];
    await tick(1);
    await service.start();

    // The first try is at 0.8s; each failure then doubles the wait: 5s, 10s, 20s.
    await vi.advanceTimersByTimeAsync(900);
    expect(server.calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(4_800); // 5.7s: the retry is due at 5.8s
    expect(server.calls).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(200);
    expect(server.calls).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(9_800); // 15.7s: next due at 15.8s
    expect(server.calls).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(200);
    expect(server.calls).toHaveLength(3);
    await vi.advanceTimersByTimeAsync(19_800); // 35.7s: next due at 35.8s
    expect(server.calls).toHaveLength(3);
    await vi.advanceTimersByTimeAsync(200);
    expect(server.calls).toHaveLength(4);

    expect(server.saved.size).toBe(1);
    expect(service.getState()).toMatchObject({ pending: 0, lastError: null });
    service.stop();
  });

  it('never waits longer than five minutes between tries', async () => {
    const { service, server, tick } = build();
    server.failNext = Array.from({ length: 60 }, networkError); // a very long outage
    const times: number[] = [];
    const original = server.sync.bind(server);
    server.sync = (records) => {
      times.push(Date.now());
      return original(records);
    };
    await tick(1);
    await service.start();
    await vi.advanceTimersByTimeAsync(3 * 60 * 60_000); // three hours without a connection
    const gaps = times.slice(1).map((t, i) => t - times[i]);
    expect(gaps.slice(0, 6)).toEqual([5_000, 10_000, 20_000, 40_000, 80_000, 160_000]);
    expect(Math.max(...gaps)).toBe(300_000);
    expect(gaps.slice(-5).every((g) => g === 300_000)).toBe(true);
    expect(service.getState().pending).toBe(1); // still safe on the phone
    service.stop();
  });

  it('knows it is offline after a network failure and retries at once when the connection returns', async () => {
    const { service, server, tick, hooks } = build();
    server.failNext = [networkError()];
    await tick(1);
    await service.start();
    await vi.advanceTimersByTimeAsync(900);
    expect(service.getState()).toMatchObject({ online: false, lastError: 'network', pending: 1 });
    hooks.connectivity(true);
    await vi.advanceTimersByTimeAsync(900); // far sooner than the 5s backoff
    expect(server.saved.size).toBe(1);
    expect(service.getState()).toMatchObject({ online: true, pending: 0 });
    service.stop();
  });

  it('"Send now" tries immediately and reports what happened', async () => {
    const { service, server, tick } = build();
    server.failNext = [networkError()];
    await tick(1);
    const failed = await service.syncNow();
    expect(failed.error).toBe('network');
    const ok = await service.syncNow();
    expect(ok).toMatchObject({ created: 1, remaining: 0 });
    service.stop();
  });
});

describe('when the sign-in has expired', () => {
  it('stops retrying, keeps every tick, and carries on after signing in again', async () => {
    const { service, server, tick, queue } = build();
    server.failNext = [authError()];
    await tick(1);
    await service.start();
    await vi.advanceTimersByTimeAsync(900);
    expect(service.getState()).toMatchObject({ needsLogin: true, lastError: 'auth', pending: 1 });

    await vi.advanceTimersByTimeAsync(30 * 60_000);
    expect(server.calls).toHaveLength(1); // no hammering the server with a dead token
    expect(await queue.pending()).toHaveLength(1);

    service.resume();
    await vi.advanceTimersByTimeAsync(900);
    expect(server.saved.size).toBe(1);
    expect(service.getState()).toMatchObject({ needsLogin: false, pending: 0, lastError: null });
    service.stop();
  });

  it('a required password change stops retries without claiming the sign-in expired', async () => {
    const { service, server, tick } = build();
    server.failNext = [new ApiError('password', 'Choose a new password.', 403)];
    await tick(1);
    await service.start();
    await vi.advanceTimersByTimeAsync(900);
    expect(service.getState()).toMatchObject({ needsLogin: false, lastError: 'password', pending: 1 });
    await vi.advanceTimersByTimeAsync(10 * 60_000);
    expect(server.calls).toHaveLength(1);
    service.stop();
  });
});

describe('stopping', () => {
  it('cancels pending work and unsubscribes', async () => {
    const { service, server, tick, hooks } = build();
    await tick(1);
    await service.start();
    service.stop();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(server.calls).toHaveLength(0);
    expect(hooks.offConn && hooks.offFg).toBe(true);
  });

  it('tells listeners about every change', async () => {
    const { service, tick } = build();
    const seen: number[] = [];
    service.subscribe((s) => seen.push(s.pending));
    await tick(1);
    await service.refreshCounts();
    expect(seen).toContain(1);
  });
});
