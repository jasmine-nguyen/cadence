import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import type { PlanReply } from '@/api/server';
import { mockAlert } from '@/test-support/alert';
import { mockAppStateChanges } from '@/test-support/appState';
import { advanceTimers } from '@/test-support/hooks';
import { ReplyDay, restDay as rest } from '@/test-support/planReply';
import { buttonsLabelled, textIn } from '@/test-support/rendered';
import { panTouch } from '@/test-support/touches';
// The Plan screen (Expo Router owns app/, so its test lives here with its week list's parts).
import Plan from '../../../app/(tabs)/plan';
import { OptionCards, SegmentedControl } from '@/components';
import { PlanPaceSheet } from '@/features/plan/PlanPaceSheet';
import { StrengthGoalSheet } from '@/features/plan/StrengthGoalSheet';
import { StrengthSheet } from '@/features/plan/StrengthSheet';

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
const mockSetReplacePlan = jest.fn();
jest.mock('@/state/store', () => ({
  useStore: () => ({
    settings: require('@/state/data').seedSettings,
    signOut: async () => {},
    setReplacePlan: mockSetReplacePlan,
  }),
}));
jest.mock('@/features/usePlanPause', () => ({ usePlanPause: () => ({ pause: jest.fn(), resume: jest.fn(), busy: false }) }));
const mockConfirmHold = jest.fn();
jest.mock('@/features/plan/useHoldWeek', () => ({ useHoldWeek: () => ({ confirm: mockConfirmHold, busy: false }) }));
jest.mock('@/features/plan/usePaceEstimate', () => ({ usePaceEstimate: () => null }));
jest.mock('@/features/plan/usePaceChange', () => ({ usePaceChange: () => ({ change: jest.fn(), adjusting: false, busy: false }) }));
const mockAddStrength = jest.fn();
jest.mock('@/features/plan/useStrengthDays', () => ({ useStrengthDays: () => ({ change: mockAddStrength, busy: false }) }));
const mockChangeGoal = jest.fn();
jest.mock('@/features/plan/useStrengthGoal', () => ({ useStrengthGoal: () => ({ change: mockChangeGoal, busy: false }) }));
const mockMoveRun = jest.fn(async () => null);
jest.mock('@/features/plan/useRunMove', () => ({ useRunMove: () => mockMoveRun }));

const DRAGGING = 'dragging…';
const RUN_TITLE = 'Walk-run 5 × 3 min';
const HINT = 'Release to reschedule';
const ROW_H = 70;
const MON_RUN = 'w-mon';
const ADDED_RUN = 'added-thu';

const walkRun = (id: string, date: string): ReplyDay => ({
  id, date, kind: 'run', title: RUN_TITLE, minutes: 30, distanceKm: null, status: 'upcoming', extras: [],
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
    strengthGoal: 'running',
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
  hosts(tree, () => true).includes(node);

async function flush() {
  await act(async () => {
    for (let i = 0; i < 10; i++) await Promise.resolve();
  });
}

// Every native view measures at the top of the window, the list's rows ROW_H tall from there.
const measureAtTop = (cb: (x: number, y: number, w: number, h: number) => void) => cb(0, 0, 466, 600);

/** Plan on screen with `reply` as GET /plan's. */
async function mountPlan(reply: PlanReply) {
  mockReply = reply;
  let tree!: TestRenderer.ReactTestRenderer;
  await act(async () => {
    tree = TestRenderer.create(<Plan />, { createNodeMock: () => ({ measureInWindow: measureAtTop, scrollTo: () => {} }) });
  });
  return tree;
}

async function renderPlan(reply: PlanReply = newPlanReply()) {
  const tree = await mountPlan(reply);
  // React Native's test stand-ins never answer a measure: answer every one (the screen measures the list, its
  // scroll view and the week's frame when a long press starts a drag).
  tree.root
    .findAll((n) => !!n.instance && jest.isMockFunction((n.instance as { measureInWindow?: unknown }).measureInWindow))
    .forEach((n) =>
      (n.instance as { measureInWindow: jest.Mock }).measureInWindow.mockImplementation(measureAtTop),
    );
  // The week list: the innermost view taking the touch that holds every day's row.
  const list = hosts(tree, (p) => typeof p.onResponderGrant === 'function' && typeof p.onLayout === 'function')
    .filter((n) => n.findAll((c) => typeof c.type === 'string' && c.props.children === RUN_TITLE).length === 3)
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
 * The native view a finger on Monday's card title lands on: the title text itself, unless a view above it (the list
 * included) takes touches whole (`pointerEvents="box-only"`), as hit-testing does on iOS.
 */
function touchTargetOnMondayTitle(list: TestRenderer.ReactTestInstance) {
  const title = list.findAll((n) => typeof n.type === 'string' && n.props.children === RUN_TITLE)[0];
  let target = title;
  for (let n = title.parent; n; n = n.parent) {
    if (typeof n.type === 'string' && (n.props.pointerEvents === 'box-only' || n.props.pointerEvents === 'none')) target = n;
    if (n === list) break;
  }
  return target;
}

/** Long-press Monday's run on its title and hold until the drag shows. Returns the touch's native target. */
async function longPressMondayTitle(tree: TestRenderer.ReactTestRenderer, list: TestRenderer.ReactTestInstance) {
  const target = touchTargetOnMondayTitle(list);
  pressRow(list, 0);
  await waitPastLongPress();
  expect(inDragMode(tree)).toBe(true); // the drag is showing
  return target;
}

/** The floating "… · dragging…" card or the "Release to reschedule" hint bar is on screen. */
function inDragMode(tree: TestRenderer.ReactTestRenderer) {
  const screen = JSON.stringify(tree.toJSON());
  return screen.includes(DRAGGING) || screen.includes(HINT);
}

let appState: ReturnType<typeof mockAppStateChanges>;
let alert: ReturnType<typeof mockAlert>;
beforeEach(() => {
  appState = mockAppStateChanges();
  alert = mockAlert();
  jest.useFakeTimers();
  mockMoveRun.mockClear();
  mockPush.mockClear();
  mockFocusCleanups.length = 0;
});
afterEach(() => {
  appState.restore();
  alert.mockRestore();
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
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    // The finger lifts, but no release or terminate reaches the list.
    await appState.send('background');
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
  });

  it('a drag whose release was lost ends when she leaves the Plan tab, saving nothing', async () => {
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    leaveTab();
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
  });

  it('a drag whose release was lost ends on her next touch on the header, saving nothing', async () => {
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    // A new touch on the header: the responder system asks every ancestor, root first, whether it captures it.
    const header = hosts(tree, (p) => p.children === 'Your plan')[0];
    const ancestors: TestRenderer.ReactTestInstance[] = [];
    for (let n = header.parent; n; n = n.parent) if (typeof n.type === 'string') ancestors.unshift(n);
    act(() => {
      ancestors.forEach((n) => n.props.onStartShouldSetResponderCapture?.(touchEvent(10, true, 5)));
    });
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
  });

  it('a drag the system cancels (terminate) ends, saving nothing', async () => {
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    act(() => list.props.onResponderMove(touchEvent(ROW_H + ROW_H / 2, true, 2)));
    act(() => list.props.onResponderTerminate(touchEvent(ROW_H + ROW_H / 2, false, 3)));
    await flush();
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
  });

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

  it('a long press still waiting when she leaves the tab never starts a drag later', async () => {
    const { tree, list } = await renderPlan();
    pressRow(list, 0);
    leaveTab();
    await waitPastLongPress();
    expect(inDragMode(tree)).toBe(false);
  });

  it('a long press still waiting when the app leaves the front never starts a drag later', async () => {
    const { tree, list } = await renderPlan();
    pressRow(list, 0);
    await appState.send('inactive');
    await waitPastLongPress();
    expect(inDragMode(tree)).toBe(false);
  });

  it('a tap on a run she added opens it, without starting a drag', async () => {
    const { tree, list } = await renderPlan();
    tapRow(list, 3);
    expect(mockPush).toHaveBeenCalledWith({ pathname: '/workout', params: { id: ADDED_RUN } });
    await waitPastLongPress();
    expect(inDragMode(tree)).toBe(false);
  });

  /** The new plan with Monday changed. */
  const withMonday = (monday: Partial<ReplyDay>): PlanReply => {
    const reply = newPlanReply();
    reply.weeks[0].days[0] = { ...reply.weeks[0].days[0], ...monday } as ReplyDay;
    return reply;
  };

  // Which page each kind of day opens is `dayTap`'s (dayTap.test.ts); here, that the tap reaches it.
  it.each([
    ['upcoming', { pathname: '/workout', params: { id: MON_RUN } }],
    ['done', `/activity/${MON_RUN}`],
  ] as const)('a tap on a plan run that is %s opens %p, without starting a drag', async (status, opened) => {
    const { tree, list } = await renderPlan(withMonday({ status }));
    tapRow(list, 0);
    expect(mockPush).toHaveBeenCalledTimes(1);
    expect(mockPush).toHaveBeenCalledWith(opened);
    await waitPastLongPress();
    expect(inDragMode(tree)).toBe(false);
  });

  it('a tap on a rest day opens nothing', async () => {
    const { list } = await renderPlan();
    tapRow(list, 1);
    await waitPastLongPress();
    expect(mockPush).not.toHaveBeenCalled();
  });

  it('a tap on a strength day opens its page', async () => {
    const strength = { id: 's-mon', title: 'Legs', status: 'past', canMarkDone: true, exercises: [] };
    const { list } = await renderPlan(withMonday({ strength } as unknown as Partial<ReplyDay>));
    tapRow(list, 0);
    expect(mockPush).toHaveBeenCalledWith({ pathname: '/workout/strength', params: { id: 's-mon' } });
  });

  // Back from the run page: Plan reloads on focus (`useServerData`), and the week she was on stays.
  it('a reload after a skip shows the run skipped, still on the week she chose', async () => {
    const twoWeeks = (status: ReplyDay['status']): PlanReply => {
      const reply = newPlanReply();
      const days = [{ ...walkRun('w-week-2', '2026-12-28'), title: 'Week 2 run', status }, rest('2026-12-29')];
      reply.weeks.push({ ...reply.weeks[0], number: 2, days } as PlanReply['weeks'][number]);
      return reply;
    };
    const tree = await mountPlan(twoWeeks('upcoming'));
    act(() => tree.root.findAll((n) => n.props.label === 'Week 2' && n.props.onPress)[0].props.onPress());
    expect(textIn(tree.root)).toContain('Week 2 run');
    expect(textIn(tree.root)).not.toContain('skipped');

    mockReply = twoWeeks('skipped');
    await act(async () => tree.update(<Plan />));
    expect(textIn(tree.root)).toContain('Week 2 run');
    expect(textIn(tree.root)).toContain('skipped');
  });

  // [A1] A long press that picks a plan run up and lifts where it started is a drag, not a tap: nothing opens.
  it('a long press on a plan run lifted in place ends the drag, saving and opening nothing', async () => {
    const { tree, list } = await renderPlan();
    await longPressMondayTitle(tree, list);
    act(() => list.props.onResponderRelease(touchEvent(ROW_H / 2, false, 3)));
    await flush();
    expect(inDragMode(tree)).toBe(false);
    expect(mockMoveRun).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();
  });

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

/** A header pill's button (the nearest pressable ancestor of its label); null if absent. */
function headerPill(tree: TestRenderer.ReactTestRenderer, label: string) {
  const labels = tree.root.findAll(
    (n) => typeof n.type !== 'string' && n.props.children === label && 'color' in n.props,
  );
  if (labels.length === 0) return null;
  let button = labels[0].parent;
  while (button && typeof button.props.onPress !== 'function') button = button.parent;
  return button!;
}

describe("Plan header's New plan button", () => {
  const NEW_PLAN = 'New plan';

  const pausedReply = (): PlanReply => ({ ...newPlanReply(), status: 'paused', pausedOn: '2026-12-20' }) as PlanReply;

  beforeEach(() => {
    mockSetReplacePlan.mockClear();
  });

  it.each([
    ['an active plan', newPlanReply],
    ['a paused plan', pausedReply],
  ])('shows New plan on %s', async (_case, reply) => {
    const tree = await mountPlan(reply());
    expect(headerPill(tree, NEW_PLAN)).not.toBeNull();
  });

  it('confirming starts onboarding asking to replace the plan; cancelling does nothing', async () => {
    const tree = await mountPlan(newPlanReply());
    act(() => headerPill(tree, NEW_PLAN)!.props.onPress());
    expect(alert).toHaveBeenCalledTimes(1);
    const [, message, buttons] = alert.mock.calls[0];
    // The confirm says what happens to the old plan: kept in her history if she did a session in it, else deleted.
    expect(message).toMatch(/history/i);
    expect(message).toMatch(/deleted/i);

    const cancel = buttons!.find((b) => b.style === 'cancel' || /cancel/i.test(b.text ?? ''));
    act(() => cancel?.onPress?.());
    expect(mockSetReplacePlan).not.toHaveBeenCalled();
    expect(mockPush).not.toHaveBeenCalled();

    const confirm = buttons!.find((b) => b !== cancel && typeof b.onPress === 'function')!;
    act(() => confirm.onPress!());
    expect(mockSetReplacePlan).toHaveBeenCalledTimes(1);
    expect(mockSetReplacePlan).toHaveBeenCalledWith(true);
    expect(mockPush).toHaveBeenCalledWith('/onboarding');
  });
});

// One Intensity pill holds both changes: its sheet stays open under the hold's confirm and closes once confirmed.
it('Ease next week only on the Intensity sheet closes the sheet only once confirmed', async () => {
  const tree = await mountPlan(newPlanReply());
  const sheet = () => tree.root.findByType(PlanPaceSheet).props;
  expect(textIn(tree.root)).not.toContain('This is too much');
  act(() => headerPill(tree, 'Intensity')!.props.onPress());
  expect(sheet().visible).toBe(true);

  act(() => sheet().onHoldWeek());
  expect(sheet().visible).toBe(true);
  act(() => mockConfirmHold.mock.calls[0][0]());
  expect(sheet().visible).toBe(false);
  act(() => tree.unmount());
});

// Strength is chosen when the plan is built, so Plan offers it only on a plan without any.
describe('Add strength', () => {
  it('is not offered on a plan that has strength days', async () => {
    const tree = await mountPlan({ ...newPlanReply(), strengthDaysPerWeek: 1 } as PlanReply);
    expect(headerPill(tree, 'Intensity')).not.toBeNull();
    expect(headerPill(tree, 'Add strength')).toBeNull();
  });

  it('on a plan without any, adds at least one day a week', async () => {
    const tree = await mountPlan(newPlanReply());
    act(() => headerPill(tree, 'Add strength')!.props.onPress());
    const sheet = tree.root.findByType(StrengthSheet);
    expect(sheet.props.visible).toBe(true);
    expect(sheet.findAllByType(SegmentedControl)[0].props.options[0].value).toBe('1'); // no 0
    act(() => buttonsLabelled(tree, 'Add strength')[0].props.onPress());
    expect(mockAddStrength).toHaveBeenCalledWith(1, 30, 'running');
    act(() => tree.unmount());
  });
});

// A plan with strength days can change only its goal: never its days or session length.
describe('Strength goal', () => {
  const withStrength = (extra: Partial<PlanReply> = {}) =>
    ({ ...newPlanReply(), strengthDaysPerWeek: 2, ...extra }) as PlanReply;

  it.each([
    ['a plan without strength days', () => newPlanReply()],
    ['a paused plan', () => withStrength({ status: 'paused', pausedOn: '2026-12-20' } as Partial<PlanReply>)],
  ])('is not offered on %s', async (_case, reply) => {
    const tree = await mountPlan(reply());
    expect(headerPill(tree, 'Strength goal')).toBeNull();
  });

  it.each([
    ['running', 'Now: Support my running'],
    ['tone', 'Now: Tone without bulk'],
  ] as const)('shows her saved goal (%s), saves a new pick and adds leg days on tone', async (strengthGoal, shown) => {
    const tree = await mountPlan(withStrength({ strengthGoal }));
    act(() => headerPill(tree, 'Strength goal')!.props.onPress());
    const sheet = tree.root.findByType(StrengthGoalSheet);
    expect(sheet.props.visible).toBe(true);
    expect(textIn(sheet)).toContain(shown);
    if (strengthGoal === 'tone') {
      // Already on tone: the same save adds the weekly leg days.
      act(() => buttonsLabelled(tree, 'Add a weekly leg day')[0].props.onPress());
      expect(mockChangeGoal).toHaveBeenCalledWith('tone');
      act(() => headerPill(tree, 'Strength goal')!.props.onPress());
    } else {
      expect(buttonsLabelled(tree, 'Save goal')[0].props.disabled).toBe(true); // her own goal again: nothing to save
    }

    const other = strengthGoal === 'tone' ? 'running' : 'tone';
    act(() => sheet.findByType(OptionCards).props.onChange(other));
    act(() => buttonsLabelled(tree, 'Save goal')[0].props.onPress());
    expect(mockChangeGoal).toHaveBeenCalledWith(other);
    expect(tree.root.findByType(StrengthGoalSheet).props.visible).toBe(false);
    act(() => tree.unmount());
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

/** A tap on row `row`: down, then up a few points away (a finger never lifts exactly where it landed). */
function tapRow(list: TestRenderer.ReactTestInstance, row: number) {
  const y = pressRow(list, row);
  act(() => list.props.onResponderRelease(touchEvent(y + 4, false, 2)));
}

/** Waits out the long press (240 ms) and lets its measuring settle. */
async function waitPastLongPress() {
  await advanceTimers(300);
  await flush();
}

/** Leaves the Plan tab: runs the screen's focus cleanups. */
function leaveTab() {
  act(() => mockFocusCleanups.splice(0).forEach((cleanup) => cleanup()));
}
