import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { buttonsLabelled, textIn } from '@/test-support/rendered';
// Onboarding step 4 (Expo Router owns app/, so its test lives here with the onboarding features).
import OnboardingAccounts from '../../../app/onboarding/accounts';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockReplace = jest.fn();
jest.mock('expo-router', () => ({ useRouter: () => ({ replace: mockReplace, back: jest.fn() }) }));
let mockStrengthDays: number | undefined = 2;
jest.mock('@/state/store', () => ({
  useStore: () => ({ onboarding: { goal: { strengthDaysPerWeek: mockStrengthDays } } }),
}));
let mockAccounts: unknown = null;
jest.mock('@/api/useServerData', () => ({
  useServerData: () => ({ data: mockAccounts, error: null, reload: jest.fn() }),
}));
jest.mock('@/features/ConnectedAccountSheet', () => ({ ConnectedAccountSheet: () => null }));

const on = { connected: true, connectedAt: '2026-12-05T09:00:00+00:00' };
const off = { connected: false, connectedAt: null };
const RUNS_ONLY_NOTE = /your plan will be runs only/i;

beforeEach(() => {
  mockReplace.mockClear();
  mockStrengthDays = 2;
});

function render() {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<OnboardingAccounts />);
  });
  return tree;
}

// [A5] COROS alone builds a runs-only plan; with her Gym Monster connected the build keeps her strength days.
test.each([
  ['only COROS', { coros: on, speediance: off }, { pathname: '/generating', params: { runsOnly: '1' } }, true],
  ['both', { coros: on, speediance: on }, { pathname: '/generating', params: {} }, false],
])('with %s connected, Build my plan opens Generating', async (_case, accounts, route, noted) => {
  mockAccounts = accounts;
  const tree = render();
  const [build] = buttonsLabelled(tree, 'Build my plan');
  expect(build.props.disabled).toBe(false);
  expect(textIn(tree.root)).toEqual(noted ? expect.stringMatching(RUNS_ONLY_NOTE) : expect.not.stringMatching(RUNS_ONLY_NOTE));

  await act(async () => build.props.onPress());

  expect(mockReplace).toHaveBeenCalledWith(route);
});

// [A6] Without COROS (or before the accounts load) there's no build; the runs-only note shows only once the
// accounts have loaded without Speediance.
test.each([
  ['not loaded', null, false],
  ['nothing connected', { coros: off, speediance: off }, true],
  ['only Speediance', { coros: off, speediance: on }, false],
])('with %s, Build my plan stays off', (_case, accounts, noted) => {
  mockAccounts = accounts;
  const tree = render();
  expect(buttonsLabelled(tree, 'Build my plan')[0].props.disabled).toBe(true);
  expect(RUNS_ONLY_NOTE.test(textIn(tree.root))).toBe(noted);
});

test('only COROS with no strength days chosen builds without the runs-only note', () => {
  mockAccounts = { coros: on, speediance: off };
  mockStrengthDays = 0;
  const tree = render();
  expect(buttonsLabelled(tree, 'Build my plan')[0].props.disabled).toBe(false);
  expect(textIn(tree.root)).not.toMatch(RUNS_ONLY_NOTE);
});
