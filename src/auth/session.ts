import * as SecureStore from 'expo-secure-store';
import { AuthError, refresh, type Tokens } from './cognito';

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

function remember(tokens: Tokens) {
  current = { idToken: tokens.idToken, expiresAt: Date.now() + tokens.expiresIn * 1000 };
}

export async function saveSession(email: string, tokens: Tokens): Promise<void> {
  await SecureStore.setItemAsync(REFRESH_TOKEN_KEY, tokens.refreshToken);
  await SecureStore.setItemAsync(EMAIL_KEY, email);
  remember(tokens);
}

export async function clearSession(): Promise<void> {
  current = null;
  await SecureStore.deleteItemAsync(REFRESH_TOKEN_KEY);
  await SecureStore.deleteItemAsync(EMAIL_KEY);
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
  inFlight ??= refreshIdToken().finally(() => {
    inFlight = null;
  });
  return inFlight;
}

async function refreshIdToken(): Promise<string> {
  const refreshToken = await SecureStore.getItemAsync(REFRESH_TOKEN_KEY);
  if (!refreshToken) throw new AuthError('signedOut', 'Log in again.');
  try {
    const tokens = await refresh(refreshToken);
    remember(tokens);
    return tokens.idToken;
  } catch (e) {
    if (e instanceof AuthError && e.kind === 'wrongCredentials') {
      await clearSession();
      throw new AuthError('signedOut', 'Log in again.');
    }
    throw e;
  }
}
