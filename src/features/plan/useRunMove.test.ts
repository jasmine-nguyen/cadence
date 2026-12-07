import { act } from 'react-test-renderer';
import { Alert } from 'react-native';
import { rescheduleWorkout, RescheduleReply, ServerError } from '@/api/server';
import { useRunMove } from '@/features/plan/useRunMove';
import { renderHook } from '@/test-support/hooks';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  rescheduleWorkout: jest.fn(),
}));
const mockLoadToday = jest.fn(async () => {});
const mockSignOut = jest.fn(async () => {});
jest.mock('@/state/store', () => ({
  useStore: () => ({ loadToday: mockLoadToday, signOut: mockSignOut }),
}));

const mockReschedule = rescheduleWorkout as jest.MockedFunction<typeof rescheduleWorkout>;

let alert: jest.SpyInstance;
beforeEach(() => {
  jest.clearAllMocks();
  alert = jest.spyOn(Alert, 'alert').mockImplementation(() => {});
});
afterEach(() => alert.mockRestore());

async function moveFailingWith(error: unknown) {
  mockReschedule.mockRejectedValueOnce(error);
  const onChanged = jest.fn();
  const onFailed = jest.fn();
  const { result } = await renderHook(() => useRunMove(onChanged));
  let note: string | null = 'unset';
  await act(async () => {
    note = await result.current('w1', '2026-12-04', onFailed);
  });
  return { note, onChanged, onFailed };
}

// A move whose reply is lost may have saved: Plan and Today reload, so the run isn't shown back on its old day.
test.each([
  ['offline', new TypeError('Network request failed'), "Couldn't move your run. Try again."],
  ['a server error', new ServerError(504), "Couldn't move your run. Try again."],
  ['a broken week rule', new ServerError(409, "breaks the week's rules", 'three_in_a_row'), 'That would make three run days in a row. Try another day.'],
  ['a run replaced meanwhile (404)', new ServerError(404, 'not found'), 'This run has just changed.'],
])('a move that fails with %s puts the run back, says why, then reloads Plan and Today', async (_case, error, message) => {
  const { note, onChanged, onFailed } = await moveFailingWith(error);

  expect(note).toBeNull();
  expect(onFailed).toHaveBeenCalledTimes(1);
  expect(alert).toHaveBeenCalledWith(message);
  expect(mockLoadToday).toHaveBeenCalledTimes(1);
  expect(onChanged).toHaveBeenCalledTimes(1);
});

test('a saved move returns the watch note and reloads Plan and Today', async () => {
  mockReschedule.mockResolvedValueOnce({ watchUpdate: 'tonight', stillOnWatch: null } as RescheduleReply);
  const onChanged = jest.fn();
  const { result } = await renderHook(() => useRunMove(onChanged));

  let note: string | null = null;
  await act(async () => {
    note = await result.current('w1', '2026-12-04', jest.fn());
  });

  expect(note).toBe('Your watch updates tonight at 10pm.');
  expect(mockLoadToday).toHaveBeenCalledTimes(1);
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(alert).not.toHaveBeenCalled();
});
