import type { AttendanceQueue, FlushResult } from './queue';
import type { ApiErrorKind } from './types';

export interface SyncState {
  pending: number;
  rejected: number;
  syncing: boolean;
  /** null until the first connectivity report. */
  online: boolean | null;
  lastSyncedAt: Date | null;
  lastError: ApiErrorKind | null;
  /** The sign-in expired. Nothing is lost; sign in again to continue. */
  needsLogin: boolean;
}

export interface SyncDeps {
  queue: AttendanceQueue;
  /** Calls back with true/false when connectivity changes; returns an unsubscribe function. */
  watchConnectivity: (onChange: (online: boolean) => void) => () => void;
  /** Calls back when the app comes to the foreground; returns an unsubscribe function. */
  watchForeground: (onForeground: () => void) => () => void;
  now?: () => Date;
  /** Called after a successful sync that sent something, so the screen can refresh. */
  onSynced?: (result: FlushResult) => void;
}

const SOON_MS = 800;
const RETRY_FIRST_MS = 5_000;
const RETRY_MAX_MS = 5 * 60_000;
const NUDGE_MS = 60_000;

/**
 * Decides when to try sending the queue: soon after a tick, when the phone gets a
 * connection back, when the app is opened, and now and then while ticks are waiting.
 * Failures back off (5s, 10s, 20s ... up to 5 minutes) so a bad signal does not drain the battery.
 */
export class SyncService {
  private state: SyncState = {
    pending: 0,
    rejected: 0,
    syncing: false,
    online: null,
    lastSyncedAt: null,
    lastError: null,
    needsLogin: false,
  };
  private listeners = new Set<(s: SyncState) => void>();
  private unsubscribers: Array<() => void> = [];
  private timer: ReturnType<typeof setTimeout> | null = null;
  private failures = 0;
  private stopped = true;
  private readonly now: () => Date;

  constructor(private readonly deps: SyncDeps) {
    this.now = deps.now ?? (() => new Date());
  }

  getState(): SyncState {
    return this.state;
  }

  subscribe(listener: (s: SyncState) => void): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }

  private set(patch: Partial<SyncState>): void {
    this.state = { ...this.state, ...patch };
    for (const l of this.listeners) l(this.state);
  }

  async start(): Promise<void> {
    this.stopped = false;
    this.unsubscribers.push(
      this.deps.watchConnectivity((online) => {
        const regained = online && this.state.online === false;
        this.set({ online });
        if (regained) {
          this.failures = 0;
          this.schedule(SOON_MS);
        }
      }),
      this.deps.watchForeground(() => {
        this.failures = 0;
        this.schedule(SOON_MS);
      }),
    );
    await this.refreshCounts();
    if (this.state.pending > 0) this.schedule(SOON_MS);
  }

  stop(): void {
    this.stopped = true;
    this.clearTimer();
    for (const off of this.unsubscribers) off();
    this.unsubscribers = [];
  }

  /** Call after the person signs in again. */
  resume(): void {
    this.failures = 0;
    this.set({ needsLogin: false, lastError: null });
    this.schedule(SOON_MS);
  }

  /** Call after a tick was added or removed. */
  async changed(): Promise<void> {
    await this.refreshCounts();
    if (this.state.pending > 0) this.schedule(SOON_MS);
  }

  /** The "Send now" button. Returns the result so the screen can say what happened. */
  async syncNow(): Promise<FlushResult> {
    this.failures = 0;
    this.clearTimer();
    return this.attempt();
  }

  async refreshCounts(): Promise<void> {
    const [pending, rejected] = await Promise.all([
      this.deps.queue.pending(),
      this.deps.queue.rejected(),
    ]);
    this.set({ pending: pending.length, rejected: rejected.length });
  }

  // --------------------------------------------------------------- internals

  private clearTimer(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
  }

  private schedule(delayMs: number): void {
    if (this.stopped || this.state.needsLogin) return;
    this.clearTimer();
    this.timer = setTimeout(() => {
      this.timer = null;
      void this.attempt();
    }, delayMs);
  }

  private async attempt(): Promise<FlushResult> {
    this.set({ syncing: true });
    let result: FlushResult;
    try {
      result = await this.deps.queue.flush();
    } finally {
      this.set({ syncing: false });
    }
    await this.refreshCounts();

    if (!result.error) {
      this.failures = 0;
      this.set({ lastError: null, lastSyncedAt: this.now() });
      if (result.sent > 0) {
        this.set({ online: true }); // the school answered, so we are certainly online
        this.deps.onSynced?.(result);
      }
      // Keep nudging while anything is still waiting (for example, left over after a refusal).
      if (this.state.pending > 0) this.schedule(NUDGE_MS);
      return result;
    }

    this.set({ lastError: result.error });
    if (result.error === 'auth' || result.error === 'password') {
      this.set({ needsLogin: result.error === 'auth' });
      return result; // retrying cannot help until the person acts
    }
    if (result.error === 'network') this.set({ online: false });
    this.failures += 1;
    const delay = Math.min(RETRY_FIRST_MS * 2 ** (this.failures - 1), RETRY_MAX_MS);
    this.schedule(delay);
    return result;
  }
}
