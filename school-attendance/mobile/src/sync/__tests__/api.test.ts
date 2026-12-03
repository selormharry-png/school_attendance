import { describe, expect, it } from 'vitest';
import { createApi } from '../../api';
import { ApiError } from '../types';

function api(handler: (url: string, init: RequestInit) => Response | Promise<Response>, token: string | null = 'tok') {
  const seen: Array<{ url: string; init: RequestInit }> = [];
  const fetchImpl = (async (url: string, init: RequestInit) => {
    seen.push({ url, init });
    return handler(url, init);
  }) as unknown as typeof fetch;
  return { client: createApi({ baseUrl: 'https://school.example/', getToken: () => token, fetchImpl, timeoutMs: 50 }), seen };
}

const json = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

async function kindOf(promise: Promise<unknown>) {
  try {
    await promise;
  } catch (e) {
    expect(e).toBeInstanceOf(ApiError);
    return (e as ApiError).kind;
  }
  throw new Error('expected a failure');
}

describe('requests', () => {
  it('sends the token, the JSON body and a clean URL', async () => {
    const { client, seen } = api(() => json({ results: [] }));
    await client.sync([]);
    expect(seen[0].url).toBe('https://school.example/api/attendance/sync');
    expect((seen[0].init.headers as Record<string, string>).Authorization).toBe('Bearer tok');
    expect(seen[0].init.body).toBe('{"records":[]}');
  });

  it('says to wait, instead of retrying, when signing in is refused for too many attempts', async () => {
    const { client } = api(() => json({ detail: 'Too many wrong passwords from this connection. Please wait 15 minutes.' }, 429));
    try {
      await client.login('t@school.example', 'pw');
      throw new Error('expected a failure');
    } catch (e) {
      expect((e as ApiError).kind).toBe('client');
      expect((e as ApiError).message).toContain('wait 15 minutes');
    }
  });

  it('does not send a token when signing in', async () => {
    const { client, seen } = api(() => json({ access_token: 'a', role: 'teacher', full_name: 'T', must_change_password: false }));
    await client.login('t@school.example', 'pw');
    expect((seen[0].init.headers as Record<string, string>).Authorization).toBeUndefined();
  });
});

describe('failures become one of five kinds', () => {
  it('no connection, timeout and unreadable replies are "network"', async () => {
    expect(await kindOf(api(() => { throw new TypeError('Network request failed'); }).client.classes())).toBe('network');
    const hang = api((_url, init) => new Promise<Response>((_res, rej) => init.signal!.addEventListener('abort', () => rej(new Error('aborted')))));
    expect(await kindOf(hang.client.classes())).toBe('network');
    // A Wi-Fi sign-in page answers 200 with HTML. That is not the school, and nothing may be marked saved.
    const portal = api(() => new Response('<html>Please sign in to Wi-Fi</html>', { status: 200 }));
    expect(await kindOf(portal.client.sync([]))).toBe('network');
    // Valid JSON of the wrong shape counts the same.
    expect(await kindOf(api(() => json({ hello: 'world' })).client.sync([]))).toBe('network');
  });

  it('401 is "auth" for normal calls but just a wrong password when signing in', async () => {
    expect(await kindOf(api(() => json({ detail: 'Not signed in.' }, 401)).client.classes())).toBe('auth');
    const login = api(() => json({ detail: 'Invalid email or password.' }, 401));
    try {
      await login.client.login('a@b.co', 'x');
    } catch (e) {
      expect((e as ApiError).kind).toBe('client');
      expect((e as ApiError).message).toBe('Invalid email or password.');
    }
  });

  it('a required password change is its own kind', async () => {
    expect(await kindOf(api(() => json({ detail: 'password_change_required' }, 403)).client.classes())).toBe('password');
    expect(await kindOf(api(() => json({ detail: 'You do not have access to this.' }, 403)).client.classes())).toBe('client');
  });

  it('server trouble and rate limits are "server"; invalid requests are "client"', async () => {
    for (const status of [500, 502, 503, 504, 408, 429]) {
      expect(await kindOf(api(() => new Response('oops', { status })).client.classes())).toBe('server');
    }
    expect(await kindOf(api(() => json({ detail: [{ msg: 'bad' }] }, 422)).client.sync([])).catch(() => 'x')).toBe('client');
  });

  it('keeps the server\'s own words when it gives them', async () => {
    const { client } = api(() => json({ detail: 'Current password is incorrect.' }, 400));
    await expect(client.changePassword('a', 'b')).rejects.toThrow('Current password is incorrect.');
  });
});
