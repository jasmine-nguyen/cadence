import { ServerError } from '@/api/server';
import { accountErrorMessage, connectionLabel, onboardingAccountsState } from '@/features/connectedAccounts';

// A failed login save (PUT /me/accounts/{service}) shows a message in the sheet, named for the service.
test.each([
  ['coros', 'login refused', "That email or password didn't work."],
  ['coros', 'login timed out', 'COROS took too long. Try again.'],
  ['coros', 'service unavailable', 'COROS seems to be down. Try again later.'],
  ['speediance', 'login refused', "That email or password didn't work."],
  ['speediance', 'login timed out', 'Speediance took too long. Try again.'],
  ['speediance', 'service unavailable', 'Speediance seems to be down. Try again later.'],
] as const)('a %s save failing with "%s" says: %s', (service, code, message) => {
  expect(accountErrorMessage(service, new ServerError(422, code))).toBe(message);
});

// Another person already saved this account (PUT /me/accounts/{service} → 409 "account in use").
test.each([
  ['coros', 'This COROS account is already used by another Cadence login.'],
  ['speediance', 'This Speediance account is already used by another Cadence login.'],
] as const)('a %s save refused as in use says: %s', (service, message) => {
  expect(accountErrorMessage(service, new ServerError(409, 'account in use'))).toBe(message);
});

test.each([
  [{ connected: true, connectedAt: '2026-12-05T09:00:00+00:00' }, 'Connected'],
  [{ connected: false, connectedAt: null }, 'Not connected'],
])('a Settings row for %j reads %s', (account, label) => {
  expect(connectionLabel(account)).toBe(label);
});

// Onboarding step 4: COROS alone builds a plan; without Speediance (no Gym Monster) it's runs only.
const on = { connected: true, connectedAt: '2026-12-05T09:00:00+00:00' };
const off = { connected: false, connectedAt: null };
test.each([
  ['not loaded yet', null, { canBuild: false, runsOnly: true }],
  ['nothing connected', { coros: off, speediance: off }, { canBuild: false, runsOnly: true }],
  ['only Speediance', { coros: off, speediance: on }, { canBuild: false, runsOnly: false }],
  ['only COROS', { coros: on, speediance: off }, { canBuild: true, runsOnly: true }],
  ['both', { coros: on, speediance: on }, { canBuild: true, runsOnly: false }],
] as const)('onboarding with %s', (_case, accounts, expected) => {
  expect(onboardingAccountsState(accounts)).toEqual(expected);
});
