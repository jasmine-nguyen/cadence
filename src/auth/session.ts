import * as SecureStore from 'expo-secure-store';
import { AuthError, refresh, revokeToken, SOMETHING_WENT_WRONG, type Tokens } from './cognito';

/**
 * The login, kept in the iOS keychain so Jas stays logged in. Two separate
 * items: a refresh token is ~1.8 KB, close to SecureStore's 2 KB warning.
 * The short-lived ID token stays in memory only.
 */
const REFRESH_TOKEN_KEY = 'cadence.refreshToken';
const EMAIL_KEY = 'cadence.email';

/** Refresh when the ID token has less than this left. */
const EXPIRY_MARGIN_MS = 60_000;

let current: { idToken: string; expiresAt: number } | null = null;
/** One refresh at a time: parallel callers share it. */
let inFlight: Promise<string> | null = null;
/** Bumped by sign out, so a refresh that finishes afterwards is dropped. */
let generation = 0;
/** A login being cleared: its refresh token, in memory only, while sign out makes its last calls. */
let leaving: string | null = null;

function remember(tokens: Tokens) {
  current = { idToken: tokens.idToken, expiresAt: Date.now() + tokens.expiresIn * 1000 };
}

export async function saveSession(email: string, tokens: Tokens): Promise<void> {
  await SecureStore.setItemAsync(REFRESH_TOKEN_KEY, tokens.refreshToken);
  await SecureStore.setItemAsync(EMAIL_KEY, email);
  remember(tokens);
}

/**
 * Forgets the login on this phone, then revokes it with Cognito (best effort: offline still signs out). The
 * keychain is emptied first, so an app killed at any point after starts signed out; `lastCalls` (e.g. telling the
 * server to stop reminders) then still run as this login, from memory, and their failure never stops the clear.
 */
export async function clearSession(lastCalls?: () => Promise<void>): Promise<void> {
  generation += 1;
  inFlight = null;
  const refreshToken = await SecureStore.getItemAsync(REFRESH_TOKEN_KEY);
  leaving = refreshToken;
  await SecureStore.deleteItemAsync(REFRESH_TOKEN_KEY);
  await SecureStore.deleteItemAsync(EMAIL_KEY);
  if (lastCalls) await lastCalls().catch(() => {});
  generation += 1;
  current = null;
  inFlight = null;
  leaving = null;
  if (refreshToken) await revokeToken(refreshToken).catch(() => {});
}

/** The stored login, if any. No network: an offline start stays logged in. */
export async function restoreSession(): Promise<{ email: string } | null> {
  const refreshToken = await SecureStore.getItemAsync(REFRESH_TOKEN_KEY);
  if (!refreshToken) return null;
  return { email: (await SecureStore.getItemAsync(EMAIL_KEY)) ?? '' };
}

/**
 * The ID token the server wants (not the access token). Refreshes when it's
 * near expiry, or always with `forceRefresh`. A refused refresh clears the
 * login and throws `signedOut`; being offline never signs out.
 */
export async function getIdToken(forceRefresh = false): Promise<string> {
  if (!forceRefresh && current && current.expiresAt - Date.now() > EXPIRY_MARGIN_MS) {
    return current.idToken;
  }
  if (!inFlight) {
    const pending = refreshIdToken().finally(() => {
      if (inFlight === pending) inFlight = null;
    });
    inFlight = pending;
  }
  return inFlight;
}

async function refreshIdToken(): Promise<string> {
  const started = generation;
  const refreshToken = leaving ?? (await SecureStore.getItemAsync(REFRESH_TOKEN_KEY));
  if (!refreshToken) throw new AuthError('signedOut', 'Log in again.');
  try {
    const tokens = await refresh(refreshToken);
    // Signed out while waiting: don't bring the old login back. Not `signedOut`,
    // so a caller reacting to it can't sign out a login made since.
    if (generation !== started) throw new AuthError('other', SOMETHING_WENT_WRONG);
    remember(tokens);
    return tokens.idToken;
  } catch (e) {
    if (e instanceof AuthError && e.kind === 'wrongCredentials' && generation === started) {
      await clearSession();
      throw new AuthError('signedOut', 'Log in again.');
    }
    throw e;
  }
}
