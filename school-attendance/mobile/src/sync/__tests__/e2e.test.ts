// End-to-end check of the phone's queue and API client against a REAL school server.
// Skipped unless E2E_API_URL is set. See the README ("Testing") for how to run it.
import { randomUUID } from 'node:crypto';
import { describe, expect, it } from 'vitest';
import { createApi } from '../../api';
import { AttendanceQueue } from '../queue';
import { ApiError, type PendingRecord, type SyncApi, type SyncResultItem } from '../types';
import { MemoryStore } from './helpers';

const URL = process.env.E2E_API_URL;
const EMAIL = process.env.E2E_TEACHER_EMAIL ?? 'teacher@example.com';
const PASSWORD = process.env.E2E_TEACHER_PASSWORD ?? '';

describe.skipIf(!URL)('against the real school server', () => {
  it('survives the full offline-to-online story', async () => {
    let token: string | null = null;
    const api = createApi({ baseUrl: URL!, getToken: () => token });

    const login = await api.login(EMAIL, PASSWORD);
    token = login.access_token;
    expect(login.role).toBe('teacher');
    expect(login.must_change_password).toBe(false);

    const classes = await api.classes();
    expect(classes.map((c) => c.name)).toEqual(['Basic 4A', 'Basic 5B', 'KG 2']);
    const [classA, classB] = classes;
    const kofi = classA.students.find((s) => s.full_name === 'Kofi Demo')!;
    const abena = classA.students.find((s) => s.full_name === 'Abena Demo')!;
    const yaw = classA.students.find((s) => s.full_name === 'Yaw Demo')!;

    // The phone: a switchable connection in front of the real server.
    let connection: 'offline' | 'online' | 'drops-reply' = 'offline';
    const link: SyncApi = {
      async sync(records: PendingRecord[]): Promise<SyncResultItem[]> {
        if (connection === 'offline') throw new ApiError('network', 'no signal');
        const results = await api.sync(records);
        if (connection === 'drops-reply') throw new ApiError('network', 'reply lost on the way back');
        return results;
      },
    };
    // Ticks are made a while ago, but never before midnight: the server lists today's ticks
    // only. The e2e server runs on school time Africa/Accra, which is UTC.
    const midnight = new Date();
    midnight.setUTCHours(0, 0, 0, 0);
    const earlier = (ms: number, floor: number) => new Date(Math.max(Date.now() - ms, midnight.getTime() + floor));
    let clock = earlier(2 * 3_600_000, 1_000);
    const queue = new AttendanceQueue(new MemoryStore(), link, {
      userKey: EMAIL, uuid: () => randomUUID(), now: () => clock,
    });

    // 1. Taking attendance with no signal: nothing is lost, nothing is sent.
    const arrivalKofi = await queue.enqueue({ student_id: kofi.id, class_id: classA.id, kind: 'in' });
    await queue.enqueue({ student_id: abena.id, class_id: classA.id, kind: 'in' });
    clock = earlier(3_600_000, 2_000);
    await queue.enqueue({ student_id: kofi.id, class_id: classA.id, kind: 'out' });
    const offline = await queue.flush();
    expect(offline).toMatchObject({ sent: 0, remaining: 3, error: 'network' });

    // 2. The signal returns: everything arrives once.
    connection = 'online';
    const online = await queue.flush();
    expect(online).toMatchObject({ created: 3, duplicate: 0, rejected: 0, remaining: 0 });
    expect(await queue.flush()).toMatchObject({ sent: 0, remaining: 0 });

    // 3. The school holds the moment the teacher ticked, not the moment it was uploaded.
    const onServer = await api.classAttendance(classA.id);
    expect(onServer).toHaveLength(3);
    const kofiIn = onServer.find((r) => r.student_id === kofi.id && r.kind === 'in')!;
    expect(new Date(kofiIn.occurred_at).getTime()).toBe(new Date(arrivalKofi.record.occurred_at).getTime());

    // 4. The reply is lost after the school saved the tick. The retry must not duplicate it.
    clock = new Date();
    await queue.enqueue({ student_id: yaw.id, class_id: classA.id, kind: 'in' });
    connection = 'drops-reply';
    expect(await queue.flush()).toMatchObject({ error: 'network', remaining: 1 });
    connection = 'online';
    expect(await queue.flush()).toMatchObject({ created: 0, duplicate: 1, remaining: 0 });
    const afterRetry = await api.classAttendance(classA.id);
    expect(afterRetry.filter((r) => r.student_id === yaw.id)).toHaveLength(1);

    // 5. A tick the school refuses is kept, with the school's own reason.
    await queue.enqueue({ student_id: abena.id, class_id: classB.id, kind: 'out' }); // Abena is not in 5B
    const refused = await queue.flush();
    expect(refused).toMatchObject({ rejected: 1, remaining: 0 });
    const [rejected] = await queue.rejected();
    expect(rejected.reason).toBe('Student is not in this class.');

    // 6. A phone clock that is wrong is caught.
    clock = new Date(Date.now() + 3_600_000);
    await queue.enqueue({ student_id: abena.id, class_id: classA.id, kind: 'out' });
    const future = await queue.flush();
    expect(future.rejected).toBe(1);
    expect((await queue.rejected()).at(-1)!.reason).toMatch(/future/i);

    // 7. An expired sign-in keeps the ticks and asks to sign in again.
    clock = new Date();
    await queue.enqueue({ student_id: abena.id, class_id: classA.id, kind: 'out' });
    const goodToken = token;
    token = 'not-a-valid-token';
    expect(await queue.flush()).toMatchObject({ error: 'auth', remaining: 1 });
    await expect(api.classes()).rejects.toMatchObject({ kind: 'auth' });
    token = goodToken;
    expect(await queue.flush()).toMatchObject({ created: 1, remaining: 0 });

    // 8. Final state on the school's side: exactly the ticks that were meant to arrive.
    const finalDay = await api.classAttendance(classA.id);
    const summary = finalDay.map((r) => `${r.student_id}:${r.kind}`).sort();
    expect(summary).toEqual(
      [`${kofi.id}:in`, `${kofi.id}:out`, `${abena.id}:in`, `${abena.id}:out`, `${yaw.id}:in`].sort(),
    );
  });

  it('refuses a wrong password in a way the app can show', async () => {
    const api = createApi({ baseUrl: URL!, getToken: () => null });
    await expect(api.login(EMAIL, 'definitely-wrong')).rejects.toMatchObject({
      kind: 'client', message: 'Invalid email or password.',
    });
  });

  it('cannot be reached: reports a network problem, not a crash', async () => {
    const api = createApi({ baseUrl: 'http://127.0.0.1:9', getToken: () => null, timeoutMs: 2000 });
    await expect(api.classes()).rejects.toMatchObject({ kind: 'network' });
  });
});
