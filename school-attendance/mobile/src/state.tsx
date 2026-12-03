import NetInfo from '@react-native-community/netinfo';
import * as Crypto from 'expo-crypto';
import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore,
  type ReactNode,
} from 'react';
import { AppState } from 'react-native';
import { createApi, type Api } from './api';
import { API_URL } from './config';
import {
  clearSession, loadLastEmail, loadSession, saveLastEmail, saveSession, store, type Session,
} from './storage';
import { loadRosters, saveRosters } from './sync/cache';
import { AttendanceQueue, type FlushResult } from './sync/queue';
import { SyncService, type SyncState } from './sync/service';
import { ApiError, type RosterClass } from './sync/types';

const IDLE: SyncState = {
  pending: 0, rejected: 0, syncing: false, online: null, lastSyncedAt: null, lastError: null, needsLogin: false,
};

export type RefreshOutcome = 'ok' | 'offline' | 'expired';

interface AppValue {
  ready: boolean;
  session: Session | null;
  lastEmail: string;
  api: Api;
  queue: AttendanceQueue | null;
  userKey: string | null;
  sync: SyncState;
  /** True when the sign-in has expired (found by a sync or by any other request). */
  signInExpired: boolean;
  classes: RosterClass[];
  classesFetchedAt: string | null;
  refreshClasses: () => Promise<RefreshOutcome>;
  noteExpired: () => void;
  ticksChanged: () => Promise<void>;
  syncNow: () => Promise<FlushResult | null>;
  signIn: (email: string, password: string) => Promise<'ok' | 'password' | 'not_staff'>;
  changePassword: (current: string, next: string) => Promise<void>;
  signOut: () => Promise<void>;
}

const AppContext = createContext<AppValue | null>(null);

export function useApp(): AppValue {
  const value = useContext(AppContext);
  if (!value) throw new Error('useApp must be used inside AppProvider');
  return value;
}

export function AppProvider({ children }: { children: ReactNode }) {
  const [ready, setReady] = useState(false);
  const [session, setSession] = useState<Session | null>(null);
  const [lastEmail, setLastEmail] = useState('');
  const [classes, setClasses] = useState<RosterClass[]>([]);
  const [classesFetchedAt, setClassesFetchedAt] = useState<string | null>(null);
  const [expiredByRequest, setExpiredByRequest] = useState(false);
  const [service, setService] = useState<SyncService | null>(null);
  const [queue, setQueue] = useState<AttendanceQueue | null>(null);

  const tokenRef = useRef<string | null>(null);
  tokenRef.current = session?.token ?? null;
  const api = useMemo(() => createApi({ baseUrl: API_URL, getToken: () => tokenRef.current }), []);

  const userKey = session ? session.email.toLowerCase() : null;
  const signedInForSync = !!session && !session.mustChangePassword;

  // Pick up the saved sign-in when the app opens (it works with no connection).
  useEffect(() => {
    (async () => {
      const [saved, email] = await Promise.all([loadSession(), loadLastEmail()]);
      if (email) setLastEmail(email);
      if (saved) setSession(saved);
      setReady(true);
    })();
  }, []);

  const loadClassesFromPhone = useCallback(async (key: string) => {
    const cached = await loadRosters(store, key);
    if (cached) {
      setClasses(cached.classes);
      setClassesFetchedAt(cached.fetchedAt);
    }
  }, []);

  // One queue and one sync service per signed-in teacher.
  useEffect(() => {
    if (!userKey || !signedInForSync) return;
    const newQueue = new AttendanceQueue(store, api, { userKey, uuid: () => Crypto.randomUUID() });
    const newService = new SyncService({
      queue: newQueue,
      watchConnectivity: (onChange) => {
        const off = NetInfo.addEventListener((s) => onChange(!!s.isConnected && s.isInternetReachable !== false));
        return () => off();
      },
      watchForeground: (onForeground) => {
        const sub = AppState.addEventListener('change', (s) => s === 'active' && onForeground());
        return () => sub.remove();
      },
    });
    setQueue(newQueue);
    setService(newService);
    void loadClassesFromPhone(userKey);
    void newService.start();
    return () => {
      newService.stop();
      setService(null);
      setQueue(null);
    };
  }, [userKey, signedInForSync, api, loadClassesFromPhone]);

  const sync = useSyncExternalStore(
    useCallback((listener: () => void) => (service ? service.subscribe(listener) : () => {}), [service]),
    () => (service ? service.getState() : IDLE),
  );

  const refreshClasses = useCallback(async (): Promise<RefreshOutcome> => {
    if (!userKey) return 'offline';
    try {
      const fresh = await api.classes();
      await saveRosters(store, userKey, fresh);
      setClasses(fresh);
      setClassesFetchedAt(new Date().toISOString());
      setExpiredByRequest(false);
      return 'ok';
    } catch (e) {
      if (e instanceof ApiError && e.kind === 'auth') {
        setExpiredByRequest(true);
        return 'expired';
      }
      return 'offline';
    }
  }, [api, userKey]);

  // Fetch the class lists when signing in, and again once a connection comes back.
  useEffect(() => {
    if (signedInForSync && (sync.online === true || sync.online === null)) void refreshClasses();
  }, [signedInForSync, sync.online, refreshClasses]);

  const signIn = useCallback<AppValue['signIn']>(async (email, password) => {
    const normalized = email.trim().toLowerCase();
    const result = await api.login(normalized, password);
    if (result.role === 'parent') return 'not_staff'; // parents use the website; keep no token
    const next: Session = {
      token: result.access_token, role: result.role, fullName: result.full_name,
      email: normalized, mustChangePassword: result.must_change_password,
    };
    tokenRef.current = next.token;
    await saveSession(next);
    await saveLastEmail(normalized);
    setLastEmail(normalized);
    setExpiredByRequest(false);
    setSession(next);
    return result.must_change_password ? 'password' : 'ok';
  }, [api]);

  const changePassword = useCallback<AppValue['changePassword']>(async (current, next) => {
    if (!session) return;
    const result = await api.changePassword(current, next);
    const updated: Session = { ...session, token: result.access_token, mustChangePassword: false };
    tokenRef.current = updated.token;
    await saveSession(updated);
    setSession(updated);
  }, [api, session]);

  // Signing out removes the sign-in only. Ticks still waiting stay on the phone, kept under
  // this teacher's name, and are sent the next time they sign in.
  const signOut = useCallback(async () => {
    await clearSession();
    tokenRef.current = null;
    setClasses([]);
    setClassesFetchedAt(null);
    setExpiredByRequest(false);
    setSession(null);
  }, []);

  const value: AppValue = {
    ready, session, lastEmail, api, queue, userKey, sync,
    signInExpired: sync.needsLogin || expiredByRequest,
    classes, classesFetchedAt, refreshClasses,
    noteExpired: () => setExpiredByRequest(true),
    ticksChanged: async () => { await service?.changed(); },
    syncNow: async () => (service ? service.syncNow() : null),
    signIn, changePassword, signOut,
  };
  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
}
