import { act } from 'react-test-renderer';
import { fetchPlanGeneration, ServerError, startPlanGeneration } from '@/api/server';
import { renderHook } from '@/test-support/hooks';
import {
  checklistDone,
  planChecklist,
  planGenerationRequest,
  profileNumber,
  usePlanGeneration,
  WATCH_NOT_SYNCED_NOTE,
} from '@/features/onboarding/planGeneration';
import type { OnboardingState } from '@/state/types';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  startPlanGeneration: jest.fn(),
  fetchPlanGeneration: jest.fn(),
}));

const onboarding = {
  step: 3,
  profile: { age: 34, sex: 'female' },
  background: { ability: 'new', frequency: 3, injuries: ['none'] },
  goal: { type: '5k', runDaysPerWeek: 4, strengthDaysPerWeek: 2 },
} as OnboardingState;

const mockSignOut = jest.fn(async () => {});
jest.mock('@/state/store', () => ({
  useStore: () => ({ onboarding, signOut: mockSignOut }),
}));

const mockStart = startPlanGeneration as jest.MockedFunction<typeof startPlanGeneration>;
const mockFetch = fetchPlanGeneration as jest.MockedFunction<typeof fetchPlanGeneration>;

// Her answers become the server's request: blank numbers left out, "3+" sent as 3, "None" as no injuries,
// the strength days she chose, her pace and run cap (Balanced with no cap when unanswered), the strength session length (30 min unless
// she picked one) and never a target date
// (the goal's default length).
test.each([
  [
    'blank weight and height, 3+ runs, no injuries, no pace, cap or session length',
    onboarding,
    {
      profile: { age: 34, sex: 'female' },
      background: { ability: 'new', runsPerWeekNow: 3, injuries: [] },
      goal: { type: '5k', runDays: 4, strengthDays: 2, progression: 'balanced', maxRunMin: null, strengthSessionMinutes: 30 },
    },
  ],
  [
    'every number filled, no runs now, two injuries, habit capped at 45 min, 45-min sessions',
    {
      step: 3,
      profile: { age: 41, weight: 64.5, height: 165, sex: 'na' },
      background: { ability: 'getting-back', frequency: 0, injuries: ['knee', 'hip'] },
      goal: {
        type: '10k',
        targetDate: '2027-03-01',
        runDaysPerWeek: 3,
        strengthDaysPerWeek: 0,
        strengthSessionMinutes: 45,
        progression: 'habit',
        maxRunMin: 45,
      },
    } as OnboardingState,
    {
      profile: { age: 41, weightKg: 64.5, heightCm: 165, sex: 'na' },
      background: { ability: 'getting-back', runsPerWeekNow: 0, injuries: ['knee', 'hip'] },
      goal: { type: '10k', runDays: 3, strengthDays: 0, progression: 'habit', maxRunMin: 45, strengthSessionMinutes: 45 },
    },
  ],
])('planGenerationRequest maps %s', (_case, answers, expected) => {
  expect(planGenerationRequest(answers)).toEqual(expected);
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
    .mockResolvedValueOnce({ status: 'done', step: 'syncing', watchSynced: true });

  await renderGeneration();
  expect(mockStart).toHaveBeenCalledTimes(1);
  expect(mockStart).toHaveBeenCalledWith(planGenerationRequest(onboarding));
  expect(result.current.state).toBe('running');

  await poll();
  expect(result.current.state).toBe('running');
  expect(result.current.step).toBe('scheduling');

  await poll();
  expect(result.current.state).toBe('done');
  expect(result.current.watchSynced).toBe(true);

  await poll();
  expect(mockFetch).toHaveBeenCalledTimes(2);
  expect(mockStart).toHaveBeenCalledTimes(1);
});

// A build can finish without reaching COROS: the screen must know, so it never claims the runs are on her watch.
test("usePlanGeneration reports the watch didn't sync when the build is done without COROS", async () => {
  mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  mockFetch.mockResolvedValueOnce({ status: 'done', step: 'syncing', watchSynced: false });

  await renderGeneration();
  expect(result.current.watchSynced).toBeUndefined();

  await poll();
  expect(result.current.state).toBe('done');
  expect(result.current.watchSynced).toBe(false);
});

// The checklist's last line only says it's syncing to COROS when the build didn't report a failed sync.
test.each([
  [false, WATCH_NOT_SYNCED_NOTE],
  [true, 'Syncing to your COROS watch'],
  [undefined, 'Syncing to your COROS watch'],
] as const)('planChecklist with watchSynced %p ends with %p', (watchSynced, last) => {
  const steps = planChecklist(4, watchSynced);
  expect(steps).toHaveLength(4);
  expect(steps[2]).toContain('4 days');
  expect(steps[3]).toBe(last);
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

  mockStart.mockRejectedValueOnce(new ServerError(409, 'accounts not connected'));
  await renderGeneration();
  expect(result.current.state).toBe('accountsMissing');
  unmount();

  // A check-in re-plan still running says so, not "Couldn't build your plan".
  mockStart.mockRejectedValueOnce(new ServerError(409, 'check-in running'));
  await renderGeneration();
  expect(result.current.state).toBe('checkInRunning');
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
    .mockResolvedValueOnce({ status: 'done', step: 'syncing', watchSynced: true });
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
