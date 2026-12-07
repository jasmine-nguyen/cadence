import type { AuthState } from '@/state/types';

/**
 * Whether the root layout sends this route back to Login: signed out anywhere but the start screen (no segment;
 * it redirects by itself) and the login routes (sign up and the code screen run signed out).
 */
export function shouldGoToLogin(segments: readonly string[], status: AuthState['status']): boolean {
  return status === 'signedOut' && segments[0] !== undefined && segments[0] !== 'login';
}
