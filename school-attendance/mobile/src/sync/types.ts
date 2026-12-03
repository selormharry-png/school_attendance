// Shared types for the offline attendance queue. Nothing in src/sync imports
// React Native, so all of it runs (and is tested) in plain Node.

export type TickKind = 'in' | 'out';

/** One tick made on this phone, waiting to reach the server. Field names match the API. */
export interface PendingRecord {
  /** Made on the phone. Lets the server accept a retried record without duplicating it. */
  client_id: string;
  student_id: number;
  class_id: number;
  kind: TickKind;
  /** When the teacher ticked, as an ISO 8601 UTC string (may be long before the sync). */
  occurred_at: string;
  source: 'tick';
}

export interface RejectedRecord {
  record: PendingRecord;
  reason: string;
  rejected_at: string;
}

export interface SyncResultItem {
  client_id: string;
  status: 'created' | 'duplicate' | 'rejected';
  reason?: string | null;
}

/** A tick that is already on the server (read back so ticks from other phones show too). */
export interface ServerRecord {
  id: number;
  student_id: number;
  class_id: number | null;
  kind: TickKind;
  occurred_at: string;
  source: string;
}

export interface RosterStudent {
  id: number;
  full_name: string;
  admission_no: string;
}

export interface RosterClass {
  id: number;
  name: string;
  students: RosterStudent[];
}

/**
 * network   - no connection, timeout, or the server could not be reached
 * auth      - the sign-in has expired; the person must sign in again
 * password  - the account must choose a new password first
 * server    - the server answered with an error; try again later
 * client    - the server refused the request as invalid (a bug or a bad record)
 */
export type ApiErrorKind = 'network' | 'auth' | 'password' | 'server' | 'client';

export class ApiError extends Error {
  constructor(
    public kind: ApiErrorKind,
    message: string,
    public status?: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

export interface KeyValueStore {
  get(key: string): Promise<string | null>;
  set(key: string, value: string): Promise<void>;
  remove(key: string): Promise<void>;
}

export interface SyncApi {
  sync(records: PendingRecord[]): Promise<SyncResultItem[]>;
}
