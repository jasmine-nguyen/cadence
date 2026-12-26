import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { ServerError, type TodayReply } from '@/api/server';
import { ProgressRing } from '@/components';
import { mockAlert } from '@/test-support/alert';
import { buttonsLabelled, pressableLabelled, textIn } from '@/test-support/rendered';
import { seedSettings } from '@/state/data';
// The Today screen (Expo Router owns app/, so its test lives here with its header).
import Today from '../../../app/(tabs)/index';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockPush = jest.fn();
const mockNavigate = jest.fn();
jest.mock('expo-router', () => ({
  useRouter: () => ({ push: mockPush, navigate: mockNavigate }),
  useIsFocused: () => true,
}));
// The network call only: the rest of the server module stays real.
const mockDismissEaseOffer = jest.fn(() => Promise.resolve({ easeOffer: false }));
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  dismissEaseOffer: () => mockDismissEaseOffer(),
}));
jest.mock('@/features/useFocusOrForegroundEffect', () => ({ useFocusOrForegroundEffect: () => {} }));
jest.mock('@/features/useWeather', () => ({ useWeather: () => null }));
jest.mock('@/features/usePlanPause', () => ({ usePlanPause: () => ({ resume: jest.fn(), busy: false }) }));
jest.mock('@/state/store', () => ({ useStore: () => mockStore }));

let mockStore: Record<string, unknown>;

/** A finished day: today's run done, and every run of the week (`done` of `total`) done or not. */
function completedReply(done: number, total: number): Extract<TodayReply, { state: 'completed' }> {
  return {
    state: 'completed',
    week: { number: 2, total: 8, workoutsDone: done, workoutsTotal: total, minutesDone: 120, minutesPlanned: 120 },
    strip: [{ date: '2026-11-25', isToday: true, dot: 'done' }],
    workout: {
      id: 'run-42',
      title: 'Easy run',
      sessionType: 'easy_run',
      date: '2026-11-25',
      minutes: 30,
      distanceKm: null,
      why: null,
      status: 'done',
    },
    result: { distanceKm: 3.1, durationS: 1800, avgPaceSPerKm: 580 },
    checkIn: null, easeOffer: false,
    targetDate: null,
  };
}

function renderTodayScreen(reply: TodayReply, store: Record<string, unknown> = {}) {
  mockStore = {
    todayState: reply.state,
    today: reply,
    todayLoadFailed: false,
    loadToday: jest.fn(),
    setTodayState: jest.fn(),
    journey: { weeksTotal: 8 },
    celebrationSeen: true,
    markCelebrationSeen: jest.fn(),
    settings: seedSettings,
    ...store,
  };
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<Today />);
  });
  return tree;
}

describe("Today screen's header on a finished day", () => {
  it.each([
    [4, 4, 1],
    [1, 4, 0.25],
  ])('fills the week ring with %i of %i runs done to %p', (done, total, fill) => {
    const tree = renderTodayScreen(completedReply(done, total));
    expect(tree.root.findByType(ProgressRing).props.progress).toBe(fill);
  });
});

it.each(['planned', 'completed'] as const)('opens this week in Plan from the week label on a %s day', (state) => {
  mockNavigate.mockClear();
  const tree = renderTodayScreen({ ...completedReply(1, 4), state } as TodayReply);
  act(() => pressableLabelled(tree.root, 'Week 2/8, open this week in your plan').props.onPress());
  expect(mockNavigate).toHaveBeenCalledWith({ pathname: '/plan', params: { week: '2' } });
});

it('opens the last week in Plan from the week label once the plan is finished', () => {
  mockNavigate.mockClear();
  const tree = renderTodayScreen(completedReply(4, 4), { todayState: 'finished' });
  act(() => pressableLabelled(tree.root, 'Week 8/8, open this week in your plan').props.onPress());
  expect(mockNavigate).toHaveBeenCalledWith({ pathname: '/plan', params: { week: '8' } });
});

describe("Today screen's Nice work card on a finished day", () => {
  it("opens the done run's Activity page from Summary", () => {
    mockPush.mockClear();
    const tree = renderTodayScreen(completedReply(4, 4));
    const summary = buttonsLabelled(tree, 'Summary');
    expect(summary).toHaveLength(1);
    expect(summary[0].props.onPress).toEqual(expect.any(Function));
    act(() => summary[0].props.onPress());
    expect(mockPush).toHaveBeenCalledWith('/activity/run-42');
  });

  it('shows no Summary on the seeded preview, which has no run to open', () => {
    // [A2] The dev switcher previews "completed" while the server's day is still planned: seed data, no real run.
    const tree = renderTodayScreen(completedReply(4, 4));
    mockStore.today = { ...completedReply(4, 4), state: 'planned' };
    act(() => tree.update(<Today />));
    expect(buttonsLabelled(tree, 'Summary')).toHaveLength(0);
  });
});

it("opens the strength day's page from its card", () => {
  mockPush.mockClear();
  const strength = { id: 'legs-1', title: 'Legs', status: 'done' as const, exercises: [] };
  const tree = renderTodayScreen({ ...completedReply(4, 4), state: 'planned', workout: null, strength } as TodayReply);
  act(() => pressableLabelled(tree.root, 'View full workout').props.onPress());
  expect(mockPush).toHaveBeenCalledWith({ pathname: '/workout/strength', params: { id: 'legs-1' } });
});

describe("Today screen's offer to ease the plan", () => {
  const OFFER = 'Runs have felt tough lately. Ease the plan?';
  const shows = (tree: TestRenderer.ReactTestRenderer, text: string) => textIn(tree.root).includes(text);

  it('shows only when the reply offers it, and sends her to Plan to hold the week or slow the pace, or hides it', async () => {
    expect(shows(renderTodayScreen({ ...completedReply(1, 4), easeOffer: false }), OFFER)).toBe(false);

    mockNavigate.mockClear();
    mockDismissEaseOffer.mockClear();
    const tree = renderTodayScreen({ ...completedReply(1, 4), easeOffer: true });
    expect(shows(tree, OFFER)).toBe(true);

    act(() => buttonsLabelled(tree, 'Hold next week')[0].props.onPress());
    expect(mockNavigate).toHaveBeenCalledWith({ pathname: '/plan', params: { ease: 'hold' } });
    act(() => buttonsLabelled(tree, 'Lower intensity')[0].props.onPress());
    expect(mockNavigate).toHaveBeenCalledWith({ pathname: '/plan', params: { ease: 'pace' } });

    // "Not now" saves the dismissal and hides the card at once, with no reload of Today.
    await act(async () => buttonsLabelled(tree, 'Not now')[0].props.onPress());
    expect(mockDismissEaseOffer).toHaveBeenCalledTimes(1);
    expect(shows(tree, OFFER)).toBe(false);
    expect(mockStore.loadToday).not.toHaveBeenCalled();

    // A later reply that offers it again (2 more hard ratings) shows it again.
    mockStore.today = { ...completedReply(1, 4), easeOffer: true };
    act(() => tree.update(<Today />));
    expect(shows(tree, OFFER)).toBe(true);
  });

  it('keeps the card and reloads Today when "Not now" fails, as the save may have landed with its reply lost', async () => {
    const alert = mockAlert();
    mockDismissEaseOffer.mockImplementationOnce(() => Promise.reject(new ServerError(503)));
    const tree = renderTodayScreen({ ...completedReply(1, 4), easeOffer: true });

    await act(async () => buttonsLabelled(tree, 'Not now')[0].props.onPress());

    expect(alert).toHaveBeenCalledWith("Couldn't hide this. Try again.");
    expect(shows(tree, OFFER)).toBe(true);
    expect(mockStore.loadToday).toHaveBeenCalledTimes(1);
    alert.mockRestore();
  });
});

// A build ends done before its watch sync. While the server says that sync is still to come, the watch line is
// calm, in place of both the never-synced and the out-of-date warnings; otherwise those warnings stay.
describe("Today screen's watch line while a new plan's sync runs", () => {
  const thirtyHoursAgo = () => new Date(Date.now() - 30 * 60 * 60 * 1000).toISOString();
  const sending = 'Your runs are on their way to your COROS watch…';
  it.each([
    ['never synced, sync pending', null, true, sending, ['Not synced yet', 'Last synced']],
    ['out of date, sync pending', thirtyHoursAgo, true, sending, ['Not synced yet', 'Last synced']],
    ['never synced, no sync pending', null, false, 'Not synced yet', [sending]],
    ['out of date, no sync pending', thirtyHoursAgo, false, 'Last synced', [sending]],
  ])('%s', (_case, syncedAt, watchSyncPending, shown, hidden) => {
    const corosSyncedAt = syncedAt === null ? null : syncedAt();
    const tree = renderTodayScreen({ ...completedReply(1, 4), corosSyncedAt, watchSyncPending });
    const text = textIn(tree.root);
    expect(text).toContain(shown);
    for (const line of hidden) expect(text).not.toContain(line);
  });
});

// While "sending" shows, Today checks again every 30 s so the line goes once the sync ends, and stops after.
it('Today re-checks every 30 seconds while a new plan sync is pending, and stops once it is not', () => {
  jest.useFakeTimers();
  try {
    const tree = renderTodayScreen({ ...completedReply(1, 4), corosSyncedAt: null, watchSyncPending: true });
    const loadToday = mockStore.loadToday as jest.Mock;
    act(() => jest.advanceTimersByTime(30 * 1000));
    expect(loadToday).toHaveBeenCalledTimes(1);

    mockStore = { ...mockStore, today: { ...completedReply(1, 4), corosSyncedAt: null, watchSyncPending: false } };
    act(() => tree.update(<Today />));
    act(() => jest.advanceTimersByTime(90 * 1000));
    expect(loadToday).toHaveBeenCalledTimes(1);
  } finally {
    jest.useRealTimers();
  }
});

// [A1] With no plan, Create your plan opens onboarding with any replace flag left by an abandoned New plan cleared,
// so this first-plan build never asks the server to replace a plan.
it("Today's Create your plan clears a left-over replace flag before opening onboarding", () => {
  mockPush.mockClear();
  const setReplacePlan = jest.fn();
  const tree = renderTodayScreen({ state: 'empty' }, { setReplacePlan });
  act(() => buttonsLabelled(tree, 'Create your plan')[0].props.onPress());
  expect(setReplacePlan).toHaveBeenCalledTimes(1);
  expect(setReplacePlan).toHaveBeenCalledWith(false);
  expect(mockPush).toHaveBeenCalledWith('/onboarding');
});
