import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { AuthError, OFFLINE_MESSAGE } from '@/auth/cognito';
import { ServerError } from '@/api/server';
import { Button, ServerLoadState } from '@/components';
import { pending } from '@/test-support/pending';
import { SHARED_REFUSALS } from '@/features/refusalMessages';
// The check-in screen (Expo Router owns app/, so its test lives here).
import Checkin from '../../../app/checkin';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
// One router for every render, so a test can see its back() calls.
const mockRouter = { back: jest.fn(), replace: jest.fn() };
jest.mock('expo-router', () => ({ useRouter: () => mockRouter }));
// One store value for every render: a new signOut each time would reload the check-in forever.
const mockStore = { signOut: jest.fn() };
jest.mock('@/state/store', () => ({ useStore: () => mockStore }));
const mockFetchCheckIn = jest.fn();
const mockDismissCheckIn = jest.fn();
const mockStartCheckIn = jest.fn();
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchCheckIn: () => mockFetchCheckIn(),
  dismissCheckIn: () => mockDismissCheckIn(),
  startCheckIn: () => mockStartCheckIn(),
}));

const textIn = (node: TestRenderer.ReactTestInstance) =>
  node
    .findAll((n) => typeof n.props.children === 'string')
    .map((n) => n.props.children as string)
    .join(' ');

let tree: TestRenderer.ReactTestRenderer | undefined;
// Unmounted after each test, so a screen still following a re-plan stops polling.
afterEach(() => act(() => tree?.unmount()));

async function renderCheckin() {
  await act(async () => {
    tree = TestRenderer.create(<Checkin />);
  });
  return tree!.root;
}

// A failed "keep my plan" save keeps her on the check-in and says so, with the questions still there.
test('the check-in shows its questions and a couldn’t-save message when closing fails to save', async () => {
  mockFetchCheckIn.mockResolvedValue({ checkIn: { due: true, missedInARow: 2 }, latest: null });
  mockDismissCheckIn.mockRejectedValue(new Error('offline'));
  const root = await renderCheckin();
  const close = root.findAll(
    (n) => n.props.accessibilityLabel === 'Dismiss' && typeof n.props.onPress === 'function',
  )[0];
  await act(async () => close.props.onPress());
  expect(textIn(root)).toContain('A niggle or minor injury');
  expect(textIn(root)).toContain("Couldn't save that");
  expect(root.findAllByType(Button).map((b) => b.props.label)).toContain('Adjust my plan');
});

const due = { checkIn: { due: true, missedInARow: 2 }, latest: null };
const running = { checkIn: { due: false, missedInARow: 0 }, latest: { status: 'running' } };
const reshaped = {
  checkIn: { due: false, missedInARow: 0 },
  latest: { status: 'done', before: { runs: 4, easyRuns: 2 }, after: { runs: 3, easyRuns: 3 }, goalShiftDays: 0 },
};
const tryAgain = (root: TestRenderer.ReactTestInstance) =>
  act(async () => root.findByType(ServerLoadState).props.onRetry());

// The server may still save the re-plan: a lost reply mustn't say "Nothing was changed".
test("a lost reply to Adjust my plan says Couldn't reach Cadence, and Try again follows the running re-plan", async () => {
  mockFetchCheckIn.mockReset().mockResolvedValueOnce(due).mockResolvedValueOnce(running);
  mockStartCheckIn.mockRejectedValueOnce(new ServerError(503));
  const root = await renderCheckin();
  const adjust = root.findAllByType(Button).find((b) => b.props.label === 'Adjust my plan')!;
  await act(async () => adjust.props.onPress());
  expect(textIn(root)).toContain("Couldn't reach Cadence");
  expect(textIn(root)).not.toContain('Nothing was changed');

  await tryAgain(root);
  expect(textIn(root)).toContain('Reshaping your week');
});

test('Adjust my plan refused while a new plan is being built says so in the shared words', async () => {
  mockFetchCheckIn.mockReset().mockResolvedValue(due);
  mockStartCheckIn.mockReset().mockRejectedValueOnce(new ServerError(409, 'plan_building'));
  const root = await renderCheckin();
  const adjust = root.findAllByType(Button).find((b) => b.props.label === 'Adjust my plan')!;
  await act(async () => adjust.props.onPress());
  expect(textIn(root)).toContain(SHARED_REFUSALS.planBuilding.title);
  expect(textIn(root)).toContain(SHARED_REFUSALS.planBuilding.message);
});

test('a failed poll says Couldn’t reach Cadence, and Try again shows the re-plan that finished meanwhile', async () => {
  jest.useFakeTimers();
  try {
    mockFetchCheckIn
      .mockReset()
      .mockResolvedValueOnce(running)
      .mockRejectedValueOnce(new AuthError('offline', OFFLINE_MESSAGE))
      .mockResolvedValueOnce(reshaped);
    const root = await renderCheckin();
    await act(async () => {
      await jest.advanceTimersByTimeAsync(2000);
    });
    expect(textIn(root)).toContain("Couldn't reach Cadence");

    await tryAgain(root);
    expect(textIn(root)).toContain('Plan reshaped for you');
    expect(textIn(root)).not.toContain("You're on track");
  } finally {
    jest.useRealTimers();
  }
});

// Try again tapped twice: the first load's slow reply mustn't replace the newer one's.
test('an older check-in load that lands after the newer one is ignored', async () => {
  const older = pending<typeof due>();
  const newer = pending<typeof running>();
  mockFetchCheckIn
    .mockReset()
    .mockRejectedValueOnce(new ServerError(503))
    .mockReturnValueOnce(older.promise)
    .mockReturnValueOnce(newer.promise);
  const root = await renderCheckin();
  const retry = root.findByType(ServerLoadState).props.onRetry;
  act(() => {
    retry();
    retry();
  });
  await act(async () => newer.resolve(running));
  await act(async () => older.resolve(due));
  expect(textIn(root)).toContain('Reshaping your week');
  expect(textIn(root)).not.toContain('Adjust my plan');
});

const pressable = (root: TestRenderer.ReactTestInstance, label: string) =>
  root.findAll((n) => n.props.accessibilityLabel === label && typeof n.props.onPress === 'function')[0];

// A full-screen modal: offline or on a server error, the ✕ is her only way out.
test("Couldn't reach Cadence has a close that goes back", async () => {
  mockFetchCheckIn.mockReset().mockRejectedValue(new ServerError(503));
  mockRouter.back.mockClear();
  const root = await renderCheckin();
  expect(textIn(root)).toContain("Couldn't reach Cadence");
  await act(async () => pressable(root, 'Close').props.onPress());
  expect(mockRouter.back).toHaveBeenCalledTimes(1);
});

test("a double tap on I'm fine sends one dismissal and goes back once", async () => {
  mockFetchCheckIn.mockReset().mockResolvedValue(due);
  let saved!: () => void;
  mockDismissCheckIn.mockReset().mockReturnValue(new Promise<void>((resolve) => (saved = resolve)));
  mockRouter.back.mockClear();
  const root = await renderCheckin();
  const imFine = () => root.find((n) => n.props.onPress && textIn(n).includes("I'm fine")).props.onPress;
  await act(async () => imFine()());
  await act(async () => imFine()());
  await act(async () => saved());
  expect(mockDismissCheckIn).toHaveBeenCalledTimes(1);
  expect(mockRouter.back).toHaveBeenCalledTimes(1);
});
