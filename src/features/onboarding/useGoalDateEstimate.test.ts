import { act } from 'react-test-renderer';
import { fetchGoalDateEstimate, GoalDateEstimate, ServerError } from '@/api/server';
import { useGoalDateEstimate } from '@/features/onboarding/useGoalDateEstimate';
import { renderHook } from '@/test-support/hooks';
import { pending } from '@/test-support/pending';
import { goalDateEstimateReply } from '@/test-support/server';
import type { OnboardingState } from '@/state/types';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchGoalDateEstimate: jest.fn(),
}));
const mockEstimate = fetchGoalDateEstimate as jest.MockedFunction<typeof fetchGoalDateEstimate>;

jest.mock('@/features/useFocusOrForegroundEffect', () => ({
  useFocusOrForegroundEffect: (effect: () => void) => require('react').useEffect(effect, [effect]),
}));

// The store's onboarding answers; setOnboarding applies the change, and the test renders again.
const answers = (targetDate?: string): OnboardingState =>
  ({
    step: 3,
    profile: {},
    background: { ability: 'new', frequency: 2, injuries: ['none'] },
    goal: { type: '5k', runDaysPerWeek: 4, progression: 'habit', targetDate },
  }) as OnboardingState;
const mockStore = {
  onboarding: answers(),
  setOnboarding: (change: (prev: OnboardingState) => OnboardingState) => {
    mockStore.onboarding = change(mockStore.onboarding);
  },
  signOut: async () => {},
};
jest.mock('@/state/store', () => ({ useStore: () => mockStore }));

const setGoal = (goal: Partial<OnboardingState['goal']>) => {
  mockStore.onboarding = { ...mockStore.onboarding, goal: { ...mockStore.onboarding.goal, ...goal } };
};

// A reply where her date (21 Feb) is 3 weeks too soon.
const reply = (overrides: Partial<GoalDateEstimate> = {}) =>
  goalDateEstimateReply({ readyBy: '2027-03-14', fits: false, weeksLate: 3, ...overrides });

beforeEach(() => {
  jest.clearAllMocks();
});

// The plan's start moved past her date (a Sunday evening): the server refuses the date, the estimate is asked
// again without it, and the date is dropped so the build isn't refused for it.
test('a date the start has moved past is dropped', async () => {
  mockStore.onboarding = answers('2027-01-10');
  mockEstimate
    .mockRejectedValueOnce(new ServerError(400, 'bad plan settings'))
    .mockResolvedValueOnce(reply({ startDate: '2027-01-11', latestTargetDate: '2027-07-11' }));

  const { result } = await renderHook(useGoalDateEstimate);

  expect(mockEstimate.mock.calls[1][0].goal.targetDate).toBeNull();
  expect(mockStore.onboarding.goal.targetDate).toBeUndefined();
  expect(result.current.reply?.startDate).toBe('2027-01-11');
});

// Her start day becomes the earliest the reply offers (nothing picked, or a pick that has become too early), and the
// estimate is asked again for it, so the goal dates follow her start week; a pick still offered is kept.
test.each([
  ['nothing picked', undefined, '2026-12-22'],
  ['a pick that has become too early', '2026-12-21', '2026-12-22'],
  ['a pick still offered', '2026-12-30', '2026-12-30'],
])('the start day with %s', async (_case, picked, expected) => {
  mockStore.onboarding = { ...answers(), goal: { ...answers().goal, startDate: picked } };
  mockEstimate.mockResolvedValue(
    reply({ earliestStartDate: '2026-12-22', latestStartDate: '2027-01-18', startDate: '2026-12-21' }),
  );

  const { rerender } = await renderHook(useGoalDateEstimate);
  await rerender();

  expect(mockStore.onboarding.goal.startDate).toBe(expected);
  expect(mockEstimate.mock.calls[mockEstimate.mock.calls.length - 1][0].goal.startDate).toBe(expected);
});

// While the reply for her new answers is on its way, the last one's note isn't shown with them.
test('a reply for her earlier answers shows no note', async () => {
  mockStore.onboarding = answers('2027-02-21');
  mockEstimate.mockResolvedValueOnce(reply());
  const { result, rerender } = await renderHook(useGoalDateEstimate);
  expect(result.current.note?.message).toContain('14 Mar');

  const next = pending<GoalDateEstimate>();
  mockEstimate.mockReturnValueOnce(next.promise);
  setGoal({ progression: 'balanced' });
  await rerender();
  expect(result.current.note).toBeNull();

  await act(async () => next.resolve(reply({ readyBy: '2027-02-28', weeksLate: 1 })));
  expect(result.current.note?.message).toContain('28 Feb');
});

// Keep the date hides the note until she changes the date (or pace).
test('Keep hides the note until the date changes', async () => {
  mockStore.onboarding = answers('2027-02-21');
  mockEstimate.mockResolvedValue(reply());
  const { result, rerender } = await renderHook(useGoalDateEstimate);
  expect(result.current.note).not.toBeNull();

  act(() => result.current.keep());
  expect(result.current.note).toBeNull();

  setGoal({ targetDate: '2027-02-28' });
  await rerender();
  expect(result.current.note).not.toBeNull();
});
