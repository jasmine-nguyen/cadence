import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { fetchPlanGeneration, ServerError, startPlanGeneration } from '@/api/server';
import { checklistDone, planGenerationRequest, usePlanGeneration } from '@/features/onboarding/planGeneration';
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
// strength always 0 (ADR-007) and never a target date (the goal's default length).
test.each([
  [
    'blank weight and height, 3+ runs, no injuries',
    onboarding,
    {
      profile: { age: 34, sex: 'female' },
      background: { ability: 'new', runsPerWeekNow: 3, injuries: [] },
      goal: { type: '5k', runDays: 4, strengthDays: 0 },
    },
  ],
  [
    'every number filled, no runs now, two injuries',
    {
      step: 3,
      profile: { age: 41, weight: 64.5, height: 165, sex: 'na' },
      background: { ability: 'getting-back', frequency: 0, injuries: ['knee', 'hip'] },
      goal: { type: '10k', targetDate: '2027-03-01', runDaysPerWeek: 3, strengthDaysPerWeek: 0 },
    } as OnboardingState,
    {
      profile: { age: 41, weightKg: 64.5, heightCm: 165, sex: 'na' },
      background: { ability: 'getting-back', runsPerWeekNow: 0, injuries: ['knee', 'hip'] },
      goal: { type: '10k', runDays: 3, strengthDays: 0 },
    },
  ],
])('planGenerationRequest maps %s', (_case, answers, expected) => {
  const body = planGenerationRequest(answers);

  expect(body).toEqual(expected);
  expect(body.profile).not.toHaveProperty('weight');
  expect(body.goal).not.toHaveProperty('targetDate');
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

let hook: ReturnType<typeof usePlanGeneration>;
function Probe() {
  hook = usePlanGeneration();
  return null;
}

let renderer: TestRenderer.ReactTestRenderer | undefined;
function unmount() {
  act(() => renderer?.unmount());
  renderer = undefined;
}
async function renderHook() {
  await act(async () => {
    renderer = TestRenderer.create(React.createElement(Probe));
  });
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

  await renderHook();
  expect(mockStart).toHaveBeenCalledTimes(1);
  expect(mockStart).toHaveBeenCalledWith(planGenerationRequest(onboarding));
  expect(hook.state).toBe('running');

  await poll();
  expect(hook.state).toBe('running');
  expect(hook.step).toBe('scheduling');

  await poll();
  expect(hook.state).toBe('done');

  await poll();
  expect(mockFetch).toHaveBeenCalledTimes(2);
  expect(mockStart).toHaveBeenCalledTimes(1);
});

// A refused or failed build never advances: a plan already there, a failed build (Try again re-posts),
// a build already running (just follow it), or a refused login (sign out).
test('usePlanGeneration shows plan exists, failure with retry, joins a running build, and signs out a refused login', async () => {
  mockStart.mockRejectedValueOnce(new ServerError(409, 'plan exists'));
  await renderHook();
  expect(hook.state).toBe('planExists');
  unmount();

  mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  mockFetch.mockResolvedValueOnce({ status: 'failed', step: 'paces' });
  await renderHook();
  await poll();
  expect(hook.state).toBe('failed');
  mockStart.mockResolvedValueOnce({ status: 'running', step: 'analysing' });
  await act(async () => {
    await hook.retry();
  });
  expect(mockStart).toHaveBeenCalledTimes(3);
  expect(hook.state).toBe('running');
  unmount();

  mockStart.mockRejectedValueOnce(new ServerError(409, 'already building'));
  mockFetch.mockResolvedValueOnce({ status: 'running', step: 'syncing' });
  await renderHook();
  await poll();
  expect(hook.state).toBe('running');
  expect(hook.step).toBe('syncing');
  unmount();

  mockStart.mockRejectedValueOnce(new ServerError(403));
  await renderHook();
  expect(mockSignOut).toHaveBeenCalledTimes(1);
});
