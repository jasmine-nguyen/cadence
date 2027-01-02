import { act } from 'react-test-renderer';
import { ServerError, setStrengthGoal } from '@/api/server';
import { useStrengthGoal } from '@/features/plan/useStrengthGoal';
import { SHARED_REFUSALS } from '@/features/refusalMessages';
import { mockAlert } from '@/test-support/alert';
import { renderHook } from '@/test-support/hooks';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  setStrengthGoal: jest.fn(),
}));
const mockLoadToday = jest.fn(async () => {});
jest.mock('@/state/store', () => ({ useStore: () => ({ loadToday: mockLoadToday, signOut: jest.fn() }) }));

/** Switches her goal to tone through the hook. */
async function changeGoal() {
  const onChanged = jest.fn();
  const setNote = jest.fn();
  const { result } = await renderHook(() => useStrengthGoal(onChanged, setNote));
  await act(async () => result.current.change('tone'));
  return { onChanged, setNote };
}

beforeEach(() => jest.clearAllMocks());

test('a new goal is saved, says what happens next and reloads Plan and Today', async () => {
  jest.mocked(setStrengthGoal).mockResolvedValue({
    strengthGoal: 'tone', changed: true, firstDay: '2026-12-09', legDays: null, exercisesPending: true, exercisesNotStarted: false,
  });
  const { onChanged, setNote } = await changeGoal();
  expect(setStrengthGoal).toHaveBeenCalledWith('tone');
  expect(setNote).toHaveBeenCalledWith(
    'Strength goal: Tone without bulk. Your workouts from Wed 9 Dec are being written for it and arrive in a few minutes.',
  );
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(mockLoadToday).toHaveBeenCalledTimes(1);
});

test('a refusal shows the shared wording and still reloads', async () => {
  const alert = mockAlert();
  jest.mocked(setStrengthGoal).mockRejectedValue(new ServerError(409, 'plan_building'));
  const { onChanged, setNote } = await changeGoal();
  expect(alert).toHaveBeenCalledWith(SHARED_REFUSALS.planBuilding.message);
  expect(setNote).not.toHaveBeenCalled();
  expect(onChanged).toHaveBeenCalledTimes(1);
  alert.mockRestore();
});
