import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import type { PlanReply } from '@/api/server';
import { mockAppStateChanges } from '@/test-support/appState';
import { panTouch } from '@/test-support/touches';
// The Plan screen (Expo Router owns app/, so its test lives here with its week list's parts).
import Plan from '../../../app/(tabs)/plan';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
// Focus effects are recorded so a test can blur the screen (leave the tab) by running their cleanups.
const mockFocusCleanups: (() => void)[] = [];
const mockPush = jest.fn();
jest.mock('expo-router', () => {
  const { useEffect } = require('react');
  return {
    useRouter: () => ({ push: mockPush, navigate: jest.fn(), setParams: jest.fn() }),
    useLocalSearchParams: () => ({}),
    useIsFocused: () => true,
    useFocusEffect: (effect: () => void | (() => void)) =>
      useEffect(() => {
        const cleanup = effect();
        if (cleanup) mockFocusCleanups.push(cleanup);
        return cleanup;
      }, [effect]),
  };
});
jest.mock('@/features/useFocusOrForegroundEffect', () => ({ useFocusOrForegroundEffect: () => {} }));
let mockReply: PlanReply;
jest.mock('@/api/useServerData', () => ({
  ...jest.requireActual('@/api/useServerData'),
  useServerData: () => ({ data: mockReply, error: null, reload: () => {} }),
}));
jest.mock('@/state/store', () => ({
  useStore: () => ({ settings: require('@/state/data').seedSettings, signOut: async () => {} }),
}));
jest.mock('@/features/usePlanPause', () => ({ usePlanPause: () => ({ pause: jest.fn(), resume: jest.fn(), busy: false }) }));
jest.mock('@/features/plan/useHoldWeek', () => ({ useHoldWeek: () => ({ hold: jest.fn(), confirm: jest.fn(), busy: false }) }));
jest.mock('@/features/plan/usePaceChange', () => ({ usePaceChange: () => ({ change: jest.fn(), adjusting: false, busy: false }) }));
jest.mock('@/features/plan/useStrengthDays', () => ({ useStrengthDays: () => ({ change: jest.fn(), busy: false }) }));
const mockMoveRun = jest.fn(async () => null);
jest.mock('@/features/plan/useRunMove', () => ({ useRunMove: () => mockMoveRun }));

const DRAGGING = 'dragging…';
const HINT = 'Release to reschedule';
const ROW_H = 70;
const MON_RUN = 'w-mon';
const ADDED_RUN = 'added-thu';

type ReplyDay = PlanReply['weeks'][number]['days'][number];
const rest = (date: string): ReplyDay => ({ date, kind: 'rest', title: null, minutes: null, distanceKm: null, status: 'upcoming', extras: [] });
const walkRun = (id: string, date: string): ReplyDay => ({
  id, date, kind: 'run', title: 'Walk/run 5 × 3 min', minutes: 30, distanceKm: null, status: 'upcoming', extras: [],
});

/** Week 1 of a new plan, all still to come (today is the Sunday before it starts). */
function newPlanReply(): PlanReply {
  return {
    goalType: '5k',
    status: 'active',
    pausedOn: null,
    today: '2026-12-20',
    targetDate: null,
    pastTarget: false,
    earliestChangeDate: '2026-12-21',
    firstPlanDay: '2026-12-21',
    lastPlanDay: '2027-02-14',
    currentWeek: 1,
    runDaysPerWeek: 3,
    strengthDaysPerWeek: 0,
    strengthSessionMinutes: 30,
    progression: 'balanced',
    maxRunMin: null,
    totals: { weeksDone: 0, weeksTotal: 8, sessionsDone: 0, sessionsTotal: 24, minutesDone: 0, minutesPlanned: 720 },
    weeks: [
      {
        number: 1, title: 'Ease in', phase: 'walk_run', deload: false,
        days: [
          walkRun(MON_RUN, '2026-12-21'), rest('2026-12-22'), walkRun('w-wed', '2026-12-23'),
          { ...rest('2026-12-24'), extras: [{ id: ADDED_RUN, title: 'Added run', minutes: 20, distanceKm: null, status: 'upcoming' }] },
          rest('2026-12-25'), walkRun('w-sat', '2026-12-26'), rest('2026-12-27'),
        ],
      },
    ],
  } as unknown as PlanReply;
}

/** One finger at `pageY` on the week list, as the responder system's touch history holds it. */
const touchEvent = (pageY: number, active: boolean, at: number) => panTouch(100, pageY, { active, at });

/** Host views (the native views a finger can land on) whose props match. */
const hosts = (tree: TestRenderer.ReactTestRenderer, match: (props: Record<string, unknown>) => boolean) =>
  tree.root.findAll((n) => typeof n.type === 'string' && match(n.props));

/**
 * Whether a native view is still mounted. Compared as the renderer's node: a host's `instance` is a fresh
 * `createNodeMock` object on every read, so it never matches itself.
 */
const mounted = (tree: TestRenderer.ReactTestRenderer, node: TestRenderer.ReactTestInstance) =>
  tree.root.findAll((n) => typeof n.type === 'string' && n === node).length > 0;

async function flush() {
  await act(async () => {
    for (let i = 0; i < 10; i++) await Promise.resolve();
  });
}

async function renderPlan() {
  mockReply = newPlanReply();
  let tree!: TestRenderer.ReactTestRenderer;
  // Every native view measures at the top of the window, the list's rows ROW_H tall from there.
  await act(async () => {
    tree = TestRenderer.create(<Plan />, {
      createNodeMock: () => ({
        measureInWindow: (cb: (x: number, y: number, w: number, h: number) => void) => cb(0, 0, 466, 600),
        scrollTo: () => {},
      }),
    });
  });
  // React Native's test stand-ins never answer a measure: answer every one (the screen measures the list, its
  // scroll view and the week's frame when a long press starts a drag).
  tree.root
    .findAll((n) => !!n.instance && jest.isMockFunction((n.instance as { measureInWindow?: unknown }).measureInWindow))
    .forEach((n) =>
      (n.instance as { measureInWindow: jest.Mock }).measureInWindow.mockImplementation(
        (cb: (x: number, y: number, w: number, h: number) => void) => cb(0, 0, 466, 600),
      ),
    );
  // The week list: the innermost view taking the touch that holds every day's row.
  const list = hosts(tree, (p) => typeof p.onResponderGrant === 'function' && typeof p.onLayout === 'function')
    .filter((n) => n.findAll((c) => typeof c.type === 'string' && c.props.children === 'Walk/run 5 × 3 min').length === 3)
    .pop()!;
  // Each day's row is the list's one laid-out view per day.
  const rows = list.findAll((n) => typeof n.type === 'string' && n !== list && typeof n.props.onLayout === 'function');
  expect(rows).toHaveLength(7);
  act(() => {
    rows.forEach((row, i) => {
      row.props.onLayout({ nativeEvent: { layout: { x: 0, y: i * ROW_H, width: 466, height: ROW_H } } });
    });
    list.props.onLayout?.({ nativeEvent: { layout: { x: 0, y: 0, width: 466, height: 7 * ROW_H } } });
  });
  return { tree, list };
}

/**
 * The native view a finger on Monday's card title lands on: the title text itself, unless a view above it (inside
 * the list) takes touches whole (`pointerEvents="box-only"`), as hit-testing does on iOS.
 */
function touchTargetOnMondayTitle(tree: TestRenderer.ReactTestRenderer, list: TestRenderer.ReactTestInstance) {
  const title = list.findAll((n) => typeof n.type === 'string' && n.props.children === 'Walk/run 5 × 3 min')[0];
  let target = title;
  for (let n = title.parent; n && n !== list; n = n.parent) {
    if (typeof n.type === 'string' && (n.props.pointerEvents === 'box-only' || n.props.pointerEvents === 'none')) target = n;
  }
  return target;
}

/** Long-press Monday's run on its title and hold until the drag shows. Returns the touch's native target. */
async function longPressMondayTitle(tree: TestRenderer.ReactTestRenderer, list: TestRenderer.ReactTestInstance) {
  const target = touchTargetOnMondayTitle(tree, list);
  const y = ROW_H / 2;
  act(() => {
    list.props.onStartShouldSetResponder?.(touchEvent(y, true, 1));
    list.props.onResponderGrant(touchEvent(y, true, 1));
  });
  await act(async () => {
    jest.advanceTimersByTime(300);
  });
  await flush();
  expect(inDragMode(tree)).toBe(true); // the drag is showing
  return target;
}

/** The floating "… · dragging…" card or the "Release to reschedule" hint bar is on screen. */
function inDragMode(tree: TestRenderer.ReactTestRenderer) {
  const screen = JSON.stringify(tree.toJSON());
  return screen.includes(DRAGGING) || screen.includes(HINT);
}

beforeEach(() => {
  jest.useFakeTimers();
  mockMoveRun.mockClear();
  mockPush.mockClear();
  mockFocusCleanups.length = 0;
});
afterEach(() => {
  jest.useRealTimers();
});

describe("Plan week view's drag-to-reschedule", () => {
  it('drag mode ends and the run moves when the finger lifts after a long-press on the card title', async () => {
    const { tree, list } = await renderPlan();
    const target = await longPressMondayTitle(tree, list);

    // Drag onto Tuesday, a rest day.
    const overTuesday = ROW_H + ROW_H / 2;
    act(() => list.props.onResponderMove(touchEvent(overTuesday, true, 2)));

    // The new architecture sends the touch's end to the view it began on: if that view was removed mid-drag, the
    // release never reaches the list's responder.
    act(() => {
      if (mounted(tree, target)) list.props.onResponderRelease(touchEvent(overTuesday, false, 3));
    });
    await flush();

    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).toHaveBeenCalledWith(MON_RUN, '2026-12-22', expect.any(Function));
  });

  it('a drag whose release was lost ends when the app leaves the front, saving nothing', async () => {
    const appState = mockAppStateChanges();
    try {
      const { tree, list } = await renderPlan();
      await longPressMondayTitle(tree, list);
      // The finger lifts, but no release or terminate reaches the list.
      await appState.send('background');
      expect(inDragMode(tree)).toBe(false);
      expect(mockMoveRun).not.toHaveBeenCalled();
    } finally {
      appState.restore();
    }
  });

  it('a drag whose release was lost ends when she leaves the Plan tab, saving nothing', async () => {
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    act(() => mockFocusCleanups.splice(0).forEach((cleanup) => cleanup()));
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
  });

  it('a drag whose release was lost ends on her next touch on the header, saving nothing', async () => {
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    // A new touch on the header: the responder system asks every ancestor, root first, whether it captures it.
    const header = tree.root.findAll((n) => typeof n.type === 'string' && n.props.children === 'Your plan')[0];
    const ancestors: TestRenderer.ReactTestInstance[] = [];
    for (let n = header.parent; n; n = n.parent) if (typeof n.type === 'string') ancestors.unshift(n);
    act(() => {
      ancestors.forEach((n) => n.props.onStartShouldSetResponderCapture?.(touchEvent(10, true, 5)));
    });
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
  });

  // [A1]
  it('a drag the system cancels (terminate) ends, saving nothing', async () => {
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    act(() => list.props.onResponderMove(touchEvent(ROW_H + ROW_H / 2, true, 2)));
    act(() => list.props.onResponderTerminate(touchEvent(ROW_H + ROW_H / 2, false, 3)));
    await flush();
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
  });

  // [A3]
  it('a swipe before the long press fires never starts a drag', async () => {
    const { tree, list } = await renderPlan();
    const y = pressRow(list, 0);
    act(() => list.props.onResponderMove(touchEvent(y + 40, true, 2)));
    await waitPastLongPress();
    expect(inDragMode(tree)).toBe(false);
    act(() => list.props.onResponderRelease(touchEvent(y + 40, false, 3)));
    expect(mockMoveRun).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
  });

  // [A4]
  it('a long press still waiting when she leaves the tab never starts a drag later', async () => {
    const { tree, list } = await renderPlan();
    pressRow(list, 0);
    act(() => mockFocusCleanups.splice(0).forEach((cleanup) => cleanup()));
    await waitPastLongPress();
    expect(inDragMode(tree)).toBe(false);
  });

  // [A5]
  it('a long press still waiting when the app leaves the front never starts a drag later', async () => {
    const appState = mockAppStateChanges();
    try {
      const { tree, list } = await renderPlan();
      pressRow(list, 0);
      await appState.send('inactive');
      await waitPastLongPress();
      expect(inDragMode(tree)).toBe(false);
    } finally {
      appState.restore();
    }
  });

  // [A6]
  it('a tap on a run she added opens it, and a tap on a plan run neither opens nor drags', async () => {
    const { tree, list } = await renderPlan();
    let y = pressRow(list, 3);
    act(() => list.props.onResponderRelease(touchEvent(y + 4, false, 2)));
    expect(mockPush).toHaveBeenCalledWith({ pathname: '/workout', params: { id: ADDED_RUN } });
    mockPush.mockClear();
    y = pressRow(list, 0, 3);
    act(() => list.props.onResponderRelease(touchEvent(y, false, 4)));
    await waitPastLongPress();
    expect(mockPush).not.toHaveBeenCalled();
    expect(inDragMode(tree)).toBe(false);
  });

  // [A7]
  it('a drag dropped on a run she added ends, saving and opening nothing', async () => {
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    const overThursday = 3 * ROW_H + ROW_H / 2;
    act(() => list.props.onResponderMove(touchEvent(overThursday, true, 2)));
    act(() => list.props.onResponderRelease(touchEvent(overThursday, false, 3)));
    await flush();
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
  });
});

/** Puts a finger down on row `row` (the list's responder takes it) without waiting for the long press. */
function pressRow(list: TestRenderer.ReactTestInstance, row: number, at = 1) {
  const y = row * ROW_H + ROW_H / 2;
  act(() => {
    list.props.onStartShouldSetResponder?.(touchEvent(y, true, at));
    list.props.onResponderGrant(touchEvent(y, true, at));
  });
  return y;
}

async function waitPastLongPress() {
  await act(async () => {
    jest.advanceTimersByTime(300);
  });
  await flush();
}
