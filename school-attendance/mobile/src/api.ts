import {
  ApiError,
  type PendingRecord,
  type RosterClass,
  type ServerRecord,
  type SyncResultItem,
} from './sync/types';

export type Role = 'admin' | 'teacher' | 'parent';

export interface TokenResponse {
  access_token: string;
  role: Role;
  full_name: string;
  must_change_password: boolean;
}

export interface ApiConfig {
  baseUrl: string;
  getToken: () => string | null;
  fetchImpl?: typeof fetch;
  timeoutMs?: number;
}

const NO_CONNECTION = 'Could not reach the school. Check the internet connection.';

/** A small client for the school's API. Every failure is turned into an ApiError with a kind. */
export function createApi(config: ApiConfig) {
  const fetchImpl = config.fetchImpl ?? fetch;
  const timeoutMs = config.timeoutMs ?? 20_000;
  const base = config.baseUrl.replace(/\/+$/, '');

  async function request<T>(
    path: string,
    init: { method?: string; body?: unknown; authenticated?: boolean } = {},
  ): Promise<T> {
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (init.body !== undefined) headers['Content-Type'] = 'application/json';
    const authenticated = init.authenticated ?? true;
    if (authenticated) {
      const token = config.getToken();
      if (token) headers.Authorization = `Bearer ${token}`;
    }

    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let response: Response;
    try {
      response = await fetchImpl(`${base}${path}`, {
        method: init.method ?? 'GET',
        headers,
        body: init.body === undefined ? undefined : JSON.stringify(init.body),
        signal: controller.signal,
      });
    } catch {
      throw new ApiError('network', NO_CONNECTION);
    } finally {
      clearTimeout(timer);
    }

    if (response.ok) {
      if (response.status === 204) return undefined as T;
      try {
        return (await response.json()) as T;
      } catch {
        // A 200 that is not JSON is usually a Wi-Fi sign-in page, not the school.
        throw new ApiError('network', NO_CONNECTION, response.status);
      }
    }

    let detail: string | undefined;
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === 'string') detail = body.detail;
    } catch {
      // not JSON: fall back to a generic message
    }

    const status = response.status;
    if (status === 401) {
      // On the sign-in call a 401 just means a wrong email or password.
      throw new ApiError(
        authenticated ? 'auth' : 'client',
        authenticated ? 'Your sign-in has expired. Please sign in again.' : (detail ?? 'Invalid email or password.'),
        status,
      );
    }
    if (status === 403 && detail === 'password_change_required') {
      throw new ApiError('password', 'You must choose a new password first.', status);
    }
    if (status === 429 && !authenticated) {
      // Signing in after too many wrong passwords from this connection: retrying will not help yet.
      throw new ApiError('client', detail ?? 'Too many attempts. Please wait a few minutes.', status);
    }
    if (status >= 500 || status === 408 || status === 429) {
      throw new ApiError('server', 'The school server is busy. We will try again.', status);
    }
    throw new ApiError('client', detail ?? 'The school could not accept that request.', status);
  }

  return {
    login: (email: string, password: string) =>
      request<TokenResponse>('/api/auth/login', {
        method: 'POST',
        body: { email, password },
        authenticated: false,
      }),

    changePassword: (currentPassword: string, newPassword: string) =>
      request<TokenResponse>('/api/auth/change-password', {
        method: 'POST',
        body: { current_password: currentPassword, new_password: newPassword },
      }),

    classes: () => request<RosterClass[]>('/api/teacher/classes'),

    classAttendance: (classId: number) =>
      request<ServerRecord[]>(`/api/teacher/classes/${classId}/attendance`),

    async sync(records: PendingRecord[]): Promise<SyncResultItem[]> {
      const body = await request<{ results?: SyncResultItem[] }>('/api/attendance/sync', {
        method: 'POST',
        body: { records },
      });
      if (!body || !Array.isArray(body.results)) {
        throw new ApiError('network', NO_CONNECTION);
      }
      return body.results;
    },
  };
}

export type Api = ReturnType<typeof createApi>;
