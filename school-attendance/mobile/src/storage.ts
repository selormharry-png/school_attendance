import AsyncStorage from '@react-native-async-storage/async-storage';
import * as SecureStore from 'expo-secure-store';
import type { Role } from './api';
import type { KeyValueStore } from './sync/types';

/** Ticks, class lists and other data kept on the phone. */
export const store: KeyValueStore = {
  get: (key) => AsyncStorage.getItem(key),
  set: (key, value) => AsyncStorage.setItem(key, value),
  remove: (key) => AsyncStorage.removeItem(key),
};

export interface Session {
  token: string;
  role: Role;
  fullName: string;
  email: string;
  mustChangePassword: boolean;
}

const SESSION_KEY = 'session';

// The sign-in token goes in the phone's secure storage (Keychain / Keystore).
export async function loadSession(): Promise<Session | null> {
  try {
    const raw = await SecureStore.getItemAsync(SESSION_KEY);
    return raw ? (JSON.parse(raw) as Session) : null;
  } catch {
    return null;
  }
}

export async function saveSession(session: Session): Promise<void> {
  await SecureStore.setItemAsync(SESSION_KEY, JSON.stringify(session));
}

export async function clearSession(): Promise<void> {
  await SecureStore.deleteItemAsync(SESSION_KEY);
}

const LAST_EMAIL_KEY = 'last-email';
export const loadLastEmail = () => store.get(LAST_EMAIL_KEY);
export const saveLastEmail = (email: string) => store.set(LAST_EMAIL_KEY, email);
