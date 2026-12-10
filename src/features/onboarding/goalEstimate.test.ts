import { act } from 'react-test-renderer';
import { fetchGoalEstimate, GoalEstimate, ServerError } from '@/api/server';
import { goalDateOptions, useGoalEstimate } from '@/features/onboarding/goalEstimate';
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

// A picked date the start has since moved past (a Sunday-evening build) must not get the range refused.
test('the range is asked for without her picked date and arrives', async () => {
  mockEstimate.mockResolvedValueOnce(RANGE);
  const { result } = await renderHook(() => useGoalEstimate(onboarding));

  expect(mockEstimate).toHaveBeenCalledTimes(1);
  expect(mockEstimate.mock.calls[0][0].goal).toMatchObject({ type: '5k', targetDate: null });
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

// [A5] Picking a date doesn't ask again (the range doesn't depend on it), so the list keeps its dates.
test('picking a goal date keeps the range without asking the server again', async () => {
  mockEstimate.mockResolvedValueOnce(RANGE);
  let answers = onboarding;
  const { result, rerender } = await renderHook(() => useGoalEstimate(answers));

  answers = { ...onboarding, goal: { ...onboarding.goal, targetDate: '2027-02-28' } };
  await rerender();

  expect(mockEstimate).toHaveBeenCalledTimes(1);
  expect(result.current).toEqual(RANGE);
});
