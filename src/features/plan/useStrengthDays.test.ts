import { act } from 'react-test-renderer';
import { fetchPlan, setStrengthDays } from '@/api/server';
import { useStrengthDays } from '@/features/plan/useStrengthDays';
import { renderHook } from '@/test-support/hooks';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchPlan: jest.fn(),
  setStrengthDays: jest.fn(),
}));
const mockLoadToday = jest.fn(async () => {});
jest.mock('@/state/store', () => ({ useStore: () => ({ loadToday: mockLoadToday, signOut: jest.fn() }) }));

/** Adds 1 day of 30 min while the server's plan has `strengthDaysPerWeek`. */
async function addStrength(strengthDaysPerWeek: number) {
  jest.mocked(fetchPlan).mockResolvedValue({ strengthDaysPerWeek } as Awaited<ReturnType<typeof fetchPlan>>);
  jest.mocked(setStrengthDays).mockResolvedValue({
    strengthChange: { added: 1, removed: 0, weeksShort: 0, firstDay: '2026-12-09', lengthChanged: false, exercisesPending: false },
    strengthSessionMinutes: 30,
  } as Awaited<ReturnType<typeof setStrengthDays>>);
  const onChanged = jest.fn();
  const setNote = jest.fn();
  const { result } = await renderHook(() => useStrengthDays(onChanged, setNote));
  await act(async () => result.current.change(1, 30, 'tone'));
  return { onChanged, setNote };
}

beforeEach(() => jest.clearAllMocks());

test('a plan without strength days gets them', async () => {
  const { onChanged, setNote } = await addStrength(0);
  expect(setStrengthDays).toHaveBeenCalledWith(1, 30, 'tone');
  expect(setNote).toHaveBeenCalledWith('1 strength day added from Wed 9 Dec.');
  expect(onChanged).toHaveBeenCalledTimes(1);
});

// Strength added on another phone: saving 1 day a week over its 2 would remove days.
test('a plan that already has strength days is left alone, and Plan reloads to show them', async () => {
  const { onChanged, setNote } = await addStrength(2);
  expect(setStrengthDays).not.toHaveBeenCalled();
  expect(setNote).toHaveBeenCalledWith('Your plan already has strength days. No change.');
  expect(onChanged).toHaveBeenCalledTimes(1);
});
