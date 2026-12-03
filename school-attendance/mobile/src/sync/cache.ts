import { localDayKey } from './queue';
import type { KeyValueStore, RosterClass, ServerRecord } from './types';

// What the phone remembers so it keeps working with no signal: the teacher's
// classes and students, and today's ticks as the school last reported them.

interface RosterCache {
  fetchedAt: string;
  classes: RosterClass[];
}

interface DayCache {
  day: string;
  fetchedAt: string;
  records: ServerRecord[];
}

async function readJson<T>(store: KeyValueStore, key: string): Promise<T | null> {
  const raw = await store.get(key);
  if (raw === null) return null;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return null;
  }
}

export async function saveRosters(
  store: KeyValueStore,
  userKey: string,
  classes: RosterClass[],
  now = new Date(),
): Promise<void> {
  const body: RosterCache = { fetchedAt: now.toISOString(), classes };
  await store.set(`rosters:${userKey}`, JSON.stringify(body));
}

export async function loadRosters(
  store: KeyValueStore,
  userKey: string,
): Promise<RosterCache | null> {
  return readJson<RosterCache>(store, `rosters:${userKey}`);
}

export async function saveServerDay(
  store: KeyValueStore,
  userKey: string,
  classId: number,
  records: ServerRecord[],
  now = new Date(),
): Promise<void> {
  const body: DayCache = { day: localDayKey(now), fetchedAt: now.toISOString(), records };
  await store.set(`day:${userKey}:${classId}`, JSON.stringify(body));
}

/** Today's ticks the school reported for this class. Yesterday's cache is ignored. */
export async function loadServerDay(
  store: KeyValueStore,
  userKey: string,
  classId: number,
  now = new Date(),
): Promise<ServerRecord[]> {
  const cache = await readJson<DayCache>(store, `day:${userKey}:${classId}`);
  return cache && cache.day === localDayKey(now) ? cache.records : [];
}

export async function forgetUserCaches(
  store: KeyValueStore,
  userKey: string,
  classIds: number[],
): Promise<void> {
  await store.remove(`rosters:${userKey}`);
  for (const id of classIds) await store.remove(`day:${userKey}:${id}`);
}
