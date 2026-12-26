import { act } from 'react-test-renderer';
import { fetchGoalDateEstimate, fetchPlanGeneration, ServerError, startPlanGeneration } from '@/api/server';
import { renderHook } from '@/test-support/hooks';
import { goalDateEstimateReply } from '@/test-support/server';
import {
  checklistDone,
  planChecklist,
  planGenerationRequest,
  profileNumber,
  usePlanGeneration,
} from '@/features/onboarding/planGeneration';
import type { OnboardingState } from '@/state/types';
import { watchSyncStatus } from '@/state/watchSync';
import { isoDate } from '@/state/dates';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  startPlanGeneration: jest.fn(),
  fetchPlanGeneration: jest.fn(),
  fetchGoalDateEstimate: jest.fn(),
}));

const onboarding = {
  step: 3,
  profile: { age: 34, sex: 'female' },
  background: { ability: 'new', frequency: 3, injuries: ['none'] },
  goal: { type: '5k', runDaysPerWeek: 4, strengthDaysPerWeek: 2 },
} as OnboardingState;

const mockSignOut = jest.fn(async () => {});
const mockSetOnboarding = jest.fn();
// The answers the store holds; a test may swap them before rendering.
const mockStore = { onboarding };
jest.mock('@/state/store', () => ({
  useStore: () => ({ onboarding: mockStore.onboarding, setOnboarding: mockSetOnboarding, signOut: mockSignOut }),
}));

const mockStart = startPlanGeneration as jest.MockedFunction<typeof startPlanGeneration>;
const mockFetch = fetchPlanGeneration as jest.MockedFunction<typeof fetchPlanGeneration>;
const mockEstimate = fetchGoalDateEstimate as jest.MockedFunction<typeof fetchGoalDateEstimate>;

// Her answers become the server's request: blank numbers left out (heart rate too, so it never clears saved values), "3+" sent as 3, "None" as no injuries,
// the strength days she chose, her pace and run cap (Balanced with no cap when unanswered), her goal date
// (null when unpicked: the goal's default length), her start day (today until step 3 sets one) and the strength session length (30 min unless she picked one)
// and goal (support her running unless she picked tone).
test.each([
  [
    'blank weight, height and heart rate, 3+ runs, no injuries, no pace, cap or session length',
    onboarding,
    {
      profile: { age: 34, sex: 'female' },
      background: { ability: 'new', runsPerWeekNow: 3, injuries: [] },
      goal: {
        type: '5k',
        runDays: 4,
        strengthDays: 2,
        progression: 'balanced',
        maxRunMin: null,
        targetDate: null,
        startDate: isoDate(new Date()),
        strengthSessionMinutes: 30,
        strengthGoal: 'running',
      },
    },
  ],
  [
    'every number filled (heart rate as a pair), no runs now, two injuries, habit capped at 45 min, 45-min sessions',
    {
      step: 3,
      profile: { age: 41, weight: 64.5, height: 165, sex: 'na', lthr: 153, maxHr: 169 },
      background: { ability: 'getting-back', frequency: 0, injuries: ['knee', 'hip'] },
      goal: {
        type: '10k',
        targetDate: '2027-03-01',
        startDate: '2026-12-23',
        runDaysPerWeek: 3,
        strengthDaysPerWeek: 0,
        strengthSessionMinutes: 45,
        strengthGoal: 'tone',
        progression: 'habit',
        maxRunMin: 45,
      },
    } as OnboardingState,
    {
      profile: { age: 41, weightKg: 64.5, heightCm: 165, sex: 'na', lthrBpm: 153, maxHrBpm: 169 },
      background: { ability: 'getting-back', runsPerWeekNow: 0, injuries: ['knee', 'hip'] },
      goal: {
        type: '10k',
        runDays: 3,
        strengthDays: 0,
        progression: 'habit',
        maxRunMin: 45,
        targetDate: '2027-03-01',
        startDate: '2026-12-23',
        strengthSessionMinutes: 45,
        strengthGoal: 'tone',
      },
    },
  ],
])('planGenerationRequest maps %s', (_case, answers, expected) => {
  expect(planGenerationRequest(answers)).toEqual(expected);
});

// No Speediance login (no Gym Monster): the build asks for no strength days, whatever she chose in step 4.
test('planGenerationRequest for a runs-only build sends 0 strength days', () => {
  expect(planGenerationRequest(onboarding, true).goal.strengthDays).toBe(0);
  expect(planGenerationRequest(onboarding).goal.strengthDays).toBe(2);
});

// Only a build started from Plan's New plan asks the server to replace her current plan; onboarding started anywhere
// else (Today's Create your plan, the plan-complete screen, older answers) never sends it, so it can't replace by accident.
test.each([
  ['started from Plan', true, true],
  ['started elsewhere (flag cleared)', false, undefined],
  ['older answers (no flag)', undefined, undefined],
])('planGenerationRequest %s sends replacePlan %p', (_case, flag, expected) => {
  const answers = { ...onboarding, ...(flag === undefined ? {} : { replacePlan: flag }) } as OnboardingState;
  const goal = planGenerationRequest(answers).goal as Record<string, unknown>;
  expect(goal.replacePlan).toBe(expected);
  expect('replacePlan' in goal).toBe(expected === true);
});

// [A1] With no start day set yet (step 3 left before its estimate loaded, or the estimate failed), the build still
// asks for the earliest day: a day no later than today, which the server moves up to the earliest. Null is older
// apps' first-Monday rule, which leaves a Sunday-evening build with an empty week.
test('planGenerationRequest with no start day asks for the earliest day, not the first-Monday rule', () => {
  const sent = planGenerationRequest(onboarding).goal.startDate;
  expect(sent).toMatch(/^\d{4}-\d{2}-\d{2}$/);
  expect(sent! <= isoDate(new Date())).toBe(true);
});

// Step 1's boxes send only what the server takes: blank, unreadable and out-of-range text is left out.
test.each([
  ['age', '34', 34],
  ['age', '34.6', 35],
  ['age', '10', 10],
  ['age', '100', 100],
  ['age', '9', undefined],
  ['age', '340', undefined],
  ['weight', '64,5', 64.5],
  ['height', '165', 165],
  ['weight', '1000', 1000],
  ['weight', '1000.5', undefined],
  ['height', '1650', undefined],
  ['weight', '', undefined],
  ['weight', '0', undefined],
  ['height', 'abc', undefined],
] as const)('profileNumber reads %s %p as %p', (field, text, expected) => {
  expect(profileNumber(field, text)).toBe(expected);
});

// The checklist ticks the server's real steps: analysing → easy paces → scheduling → syncing to COROS.
test.each([
  ['analysing', 'running', 0],
  ['paces', 'running', 1],
  ['scheduling', 'running', 2],
  ['syncing', 'running', 3],
  ['syncing', 'done', 4],
] as const)('checklistDone ticks the steps before %s while %s', (step, status, done) => {
  expect(checklistDone(step, status)).toBe(done);
});

let result: { current: ReturnType<typeof usePlanGeneration> };
let unmount = () => {};
async function renderGeneration() {
  ({ result, unmount } = await renderHook(usePlanGeneration));
}

async function poll() {
  await act(async () => {
    jest.advanceTimersByTime(2000);
  });
}

beforeEach(() => {
  jest.clearAllMocks();
  jest.useFakeTimers();
});
afterEach(() => {
  unmount();
  jest.useRealTimers();
});

// Build my plan starts the build once, follows it every 2s, and stops when it's done.
test('usePlanGeneration starts the build with her answers and follows it to done', async () => {
  mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  mockFetch
    .mockResolvedValueOnce({ status: 'running', step: 'scheduling' })
    .mockResolvedValueOnce({ status: 'done', step: 'scheduling' });

  await renderGeneration();
  expect(mockStart).toHaveBeenCalledTimes(1);
  expect(mockStart).toHaveBeenCalledWith(planGenerationRequest(onboarding));
  expect(result.current.state).toBe('running');

  await poll();
  expect(result.current.state).toBe('running');
  expect(result.current.step).toBe('scheduling');

  await poll();
  expect(result.current.state).toBe('done');

  await poll();
  expect(mockFetch).toHaveBeenCalledTimes(2);
  expect(mockStart).toHaveBeenCalledTimes(1);
});

// The build ends done once the plan is saved and sends the runs to the watch after, so the last line says they're
// on their way.
// It reads the same as Today's line right after a build, without the trailing '…'.
test('planChecklist ends with the runs on their way to the watch, as Today says right after a build', () => {
  const steps = planChecklist(4);
  expect(steps).toHaveLength(4);
  expect(steps.slice(0, 3)).toEqual([
    'Analysing your running background',
    'Setting your effort targets',
    'Scheduling around your 4 days',
  ]);
  expect(steps[3]).toBe('Your runs are on their way to your COROS watch');
  expect(`${steps[3]}…`).toBe(watchSyncStatus(null, new Date(), true).label);
});

// A refused or failed build never advances: a plan already there, her accounts not connected, a failed build (Try again re-posts),
// a build already running (just follow it), or a refused login (sign out).
test('usePlanGeneration shows plan exists, accounts missing, failure with retry, joins a running build, and signs out a refused login', async () => {
  mockStart.mockRejectedValueOnce(new ServerError(409, 'plan exists'));
  await renderGeneration();
  expect(result.current.state).toBe('planExists');
  unmount();

  mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  mockFetch.mockResolvedValueOnce({ status: 'failed', step: 'paces' });
  await renderGeneration();
  await poll();
  expect(result.current.state).toBe('failed');
  mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  await act(async () => {
    await result.current.retry();
  });
  expect(mockStart).toHaveBeenCalledTimes(3);
  expect(result.current.state).toBe('running');
  unmount();

  mockStart.mockRejectedValueOnce(new ServerError(409, 'already building'));
  mockFetch.mockResolvedValueOnce({ status: 'running', step: 'syncing' });
  await renderGeneration();
  await poll();
  expect(result.current.state).toBe('running');
  expect(result.current.step).toBe('syncing');
  unmount();

  mockStart.mockRejectedValueOnce(new ServerError(403));
  await renderGeneration();
  expect(mockSignOut).toHaveBeenCalledTimes(1);
  unmount();

  for (const code of ['accounts not connected', 'gym not connected']) {
    mockStart.mockRejectedValueOnce(new ServerError(409, code));
    await renderGeneration();
    expect(result.current.state).toBe('accountsMissing');
    unmount();
  }

  // A check-in re-plan still running says so, not "Couldn't build your plan".
  mockStart.mockRejectedValueOnce(new ServerError(409, 'check-in running'));
  await renderGeneration();
  expect(result.current.state).toBe('checkInRunning');
  unmount();

  mockStart.mockRejectedValueOnce(new ServerError(409, 'pace change running'));
  await renderGeneration();
  expect(result.current.state).toBe('paceChangeRunning');
  unmount();

  // A usage limit says which one and the day it lifts, not "Couldn't build your plan".
  mockStart.mockRejectedValueOnce(new ServerError(409, 'plan_build_limit', undefined, { availableFrom: '2027-01-14' }));
  await renderGeneration();
  expect(result.current.state).toEqual({ title: 'Plan limit reached', message: expect.stringContaining('14 Jan') });
});

// [A1] The screen picks its copy by why it failed: a failed build says "Couldn't build your plan",
// an offline start or poll says "Couldn't reach Cadence". 'none' after a start can't advance either.
test.each([
  ['the server reports the build failed', 'build', false],
  ['the server reports no build', 'none', false],
  ['the start call is offline', 'startOffline', true],
  ['the server refuses her answers', 'startRefused', false],
  ['a poll is offline', 'pollOffline', true],
] as const)('usePlanGeneration fails without advancing when %s', async (_case, kind, unreachable) => {
  const offline = new TypeError('Network request failed');
  if (kind === 'startOffline') mockStart.mockRejectedValueOnce(offline);
  else if (kind === 'startRefused') mockStart.mockRejectedValueOnce(new ServerError(400, 'bad plan settings'));
  else mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  if (kind === 'build') mockFetch.mockResolvedValueOnce({ status: 'failed', step: 'paces' });
  if (kind === 'none') mockFetch.mockResolvedValueOnce({ status: 'none' });
  if (kind === 'pollOffline') mockFetch.mockRejectedValueOnce(offline);

  await renderGeneration();
  if (kind !== 'startOffline' && kind !== 'startRefused') await poll();

  expect(result.current.state).toBe('failed');
  expect(result.current.unreachable).toBe(unreachable);
  expect(mockSignOut).not.toHaveBeenCalled();
});

// [A2] Wifi drops mid-build, then Try again picks the running build back up instead of starting a second one.
test('usePlanGeneration Try again after an offline poll follows the build already running', async () => {
  mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  mockFetch
    .mockRejectedValueOnce(new TypeError('Network request failed'))
    .mockResolvedValueOnce({ status: 'done', step: 'scheduling' });
  await renderGeneration();
  await poll();
  expect(result.current.state).toBe('failed');

  mockStart.mockRejectedValueOnce(new ServerError(409, 'already building'));
  await act(async () => {
    await result.current.retry();
  });
  expect(result.current.state).toBe('running');
  expect(result.current.unreachable).toBe(false);

  await poll();
  expect(result.current.state).toBe('done');
});

// [A3] Leaving the Generating screen stops following the build.
test('usePlanGeneration stops polling once the screen is gone', async () => {
  mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  mockFetch.mockResolvedValue({ status: 'running', step: 'paces' });
  await renderGeneration();
  await poll();
  expect(mockFetch).toHaveBeenCalledTimes(1);

  unmount();
  await poll();
  await poll();
  expect(mockFetch).toHaveBeenCalledTimes(1);
});

// Her goal date can fall before the plan's start by the time she builds (picked on a Sunday evening, built after
// 21:00): the server refuses it, so a date the estimate says is now out of range is dropped and the build starts
// with the goal's default length. A date still in range keeps the refusal (something else was wrong).
test.each([
  ['the start moved past the date', '2027-01-11', true],
  ['the date is still in range', '2027-01-04', false],
])('usePlanGeneration with a refused goal date when %s', async (_case, startDate, dropped) => {
  mockStore.onboarding = { ...onboarding, goal: { ...onboarding.goal, targetDate: '2027-01-10' } };
  mockStart
    .mockRejectedValueOnce(new ServerError(400, 'bad plan settings'))
    .mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  mockEstimate.mockResolvedValueOnce(goalDateEstimateReply({ startDate, latestTargetDate: '2027-07-11' }));
  try {
    await renderGeneration();
  } finally {
    mockStore.onboarding = onboarding;
  }

  expect(mockEstimate.mock.calls[0][0].goal.targetDate).toBeNull();
  expect(mockSetOnboarding).toHaveBeenCalledTimes(dropped ? 1 : 0);
  expect(result.current.state).toBe(dropped ? 'running' : 'failed');
  if (dropped) expect(mockStart.mock.calls[1][0].goal.targetDate).toBeNull();
});
