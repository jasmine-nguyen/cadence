import { ServerError, type AccountConnection, type AccountsReply, type AccountService } from '@/api/server';

export const SERVICE_NAMES: Record<AccountService, string> = { coros: 'COROS', speediance: 'Speediance' };

/** The regions each service signs in to (the server refuses others); the first is the default. */
export const SERVICE_REGIONS: Record<AccountService, readonly string[]> = {
  coros: ['us', 'eu', 'asia', 'cn'],
  speediance: ['Global', 'EU'],
};

/** What a failed login save says in the sheet. */
export function accountErrorMessage(service: AccountService, error: unknown): string {
  const name = SERVICE_NAMES[service];
  if (error instanceof ServerError && error.status === 422) {
    if (error.code === 'login refused') return "That email or password didn't work.";
    if (error.code === 'wrong region') return 'That login works, but not in this region. Try another one.';
    if (error.code === 'login timed out') return `${name} took too long. Try again.`;
    if (error.code === 'service unavailable') return `${name} seems to be down. Try again later.`;
  }
  if (error instanceof ServerError && error.status === 409 && error.code === 'account in use') {
    return `This ${name} account is already used by another Cadence login.`;
  }
  return error instanceof Error ? error.message : `Couldn't save your ${name} login. Try again.`;
}

/** A Settings row's value. */
export function connectionLabel(account: AccountConnection): string {
  return account.connected ? 'Connected' : 'Not connected';
}

/**
 * Onboarding step 5's rule: COROS alone is enough to build a plan; without Speediance (no Gym Monster) the plan is
 * runs only (the build is sent 0 strength days, as the server refuses strength days without a Speediance login).
 */
export function onboardingAccountsState(accounts: AccountsReply | null): { canBuild: boolean; runsOnly: boolean } {
  return { canBuild: !!accounts?.coros.connected, runsOnly: !!accounts && !accounts.speediance.connected };
}
