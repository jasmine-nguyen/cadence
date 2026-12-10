import { act } from 'react-test-renderer';
import { fetchGoalEstimate, GoalEstimate, ServerError } from '@/api/server';
import { estimateWarning, goalDateOptions, useGoalEstimate } from '@/features/onboarding/goalEstimate';
import { renderHook } from '@/test-support/hooks';
import { pending } from '@/test-support/pending';
import type { OnboardingState } from '@/state/types';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchGoalEstimate: jest.fn(),
}));
jest.mock('expo-notifications', () => require('@/test-support/notifications').notificationsModule);
const mockEstimate =fetchGoalEstimate as jest.MockedFunction<typeof fetchGoalEstimate>;

// The plan starts Monday 23 Nov 2026; week 26 ends Sunday 23 May 2027.
const RANGE = { startDate: '2026-11-23', lastDate: '2027-05-23' };

beforeEach(() => jest.clearAllMocks());

test('the goal-date list is "Not set", then each plan week\'s Sunday from week 1 to week 26', () => {
  const options = goalDateOptions(RANGE);

  expect(options).toHaveLength(27);
  expect(options.slice(0, 3)).toEqual([
    { value: 'none', label: 'Not set' },
    { value: '2026-11-29', label: 'Sun 29 Nov · 1 week' },
    { value: '2026-12-06', label: 'Sun 6 Dec · 2 weeks' },
  ]);
  expect(options[14]).toEqual({ value: '2027-02-28', label: 'Sun 28 Feb · 14 weeks' });
  expect(options[26]).toEqual({ value: '2027-05-23', label: 'Sun 23 May · 26 weeks' });
});

test('without the server\'s range the list offers only "Not set"', () => {
  expect(goalDateOptions(null)).toEqual([{ value: 'none', label: 'Not set' }]);
});

const onboarding = {
  step: 3,
  profile: {},
  background: { ability: 'new', frequency: 0, injuries: ['none'] },
  goal: { type: '5k', runDaysPerWeek: 4, targetDate: '2026-11-29' },
} as OnboardingState;

// The picked date goes too: the server says how her pace fits it (and gives the range alone for a stale one).
test('the range is asked for with her picked date and arrives', async () => {
  mockEstimate.mockResolvedValueOnce(RANGE);
  const { result } = await renderHook(() => useGoalEstimate(onboarding));

  expect(mockEstimate).toHaveBeenCalledTimes(1);
  expect(mockEstimate.mock.calls[0][0].goal).toMatchObject({ type: '5k', targetDate: '2026-11-29' });
  expect(result.current).toEqual(RANGE);
});

test.each([
  ['refused (400)', new ServerError(400, 'bad plan settings')],
  ['offline', new Error('Network request failed')],
])('a failed range (%s) gives null, so only "Not set" is offered', async (_case, error) => {
  mockEstimate.mockRejectedValueOnce(error);
  const { result } = await renderHook(() => useGoalEstimate(onboarding));
  expect(result.current).toBeNull();
});

// [A4] Her answers change while the first range is still on its way: the older reply landing last never replaces
// the newer one (e.g. a Sunday-evening reply moved on a week).
test("only the newest answers' range shows, whatever order the replies land in", async () => {
  const first = pending<GoalEstimate>();
  const second = pending<GoalEstimate>();
  mockEstimate.mockReturnValueOnce(first.promise).mockReturnValueOnce(second.promise);
  let answers = onboarding;
  const { result, rerender } = await renderHook(() => useGoalEstimate(answers));

  answers = { ...onboarding, goal: { ...onboarding.goal, runDaysPerWeek: 3 } };
  await rerender();
  expect(mockEstimate).toHaveBeenCalledTimes(2);
  const newer = { startDate: '2026-11-30', lastDate: '2027-05-30' };
  await act(async () => second.resolve(newer));
  await act(async () => first.resolve(RANGE));

  expect(result.current).toEqual(newer);
});

// [A5] Picking a date asks again for its estimate; meanwhile the list keeps its dates but drops the old estimate.
test('picking a goal date keeps the range while its estimate is on its way', async () => {
  const late = { ...RANGE, readyDate: '2027-01-31', weeksLate: 9, tooFar: false, fasterPace: null, smallerGoal: null };
  const next = pending<GoalEstimate>();
  mockEstimate.mockResolvedValueOnce(late).mockReturnValueOnce(next.promise);
  let answers = onboarding;
  const { result, rerender } = await renderHook(() => useGoalEstimate(answers));

  answers = { ...onboarding, goal: { ...onboarding.goal, targetDate: '2027-02-28' } };
  await rerender();

  expect(mockEstimate).toHaveBeenCalledTimes(2);
  expect(mockEstimate.mock.calls[1][0].goal).toMatchObject({ targetDate: '2027-02-28' });
  expect(result.current).toEqual(RANGE);
  await act(async () => next.resolve({ ...late, readyDate: null, weeksLate: 0 }));
  expect(result.current).toMatchObject({ weeksLate: 0 });
});

// The server's estimate for a goal that fits its date (the plan starts Monday 23 Nov 2026).
const FITS = { ...RANGE, readyDate: '2027-01-31', weeksLate: 0, tooFar: false, fasterPace: null, smallerGoal: null };

test('a pace that misses her date says how late it is and offers what can give; one that fits shows nothing', () => {
  expect(estimateWarning(null, 'habit')).toBeNull();
  expect(estimateWarning(FITS, 'balanced')).toBeNull();

  expect(
    estimateWarning({ ...FITS, readyDate: '2027-03-14', weeksLate: 3, fasterPace: 'goal_date', smallerGoal: 'habit' }, 'habit'),
  ).toEqual({
    text: "At this pace you'd be ready around 14 March, 3 weeks after your goal date.",
    moveTo: '2027-03-14',
    fasterPace: 'goal_date',
    smallerGoal: 'habit',
  });
  expect(estimateWarning({ ...FITS, readyDate: '2027-02-28', weeksLate: 1 }, 'balanced')).toEqual({
    text: "At this pace you'd be ready around 28 February, 1 week after your goal date.",
    moveTo: '2027-02-28',
    fasterPace: null,
    smallerGoal: null,
  });
  expect(estimateWarning({ ...FITS, readyDate: null, tooFar: true, smallerGoal: '5k' }, 'habit')).toEqual({
    text: "At this pace you'd need more than 26 weeks to be ready.",
    moveTo: null,
    fasterPace: null,
    smallerGoal: '5k',
  });
});
