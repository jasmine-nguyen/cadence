import { act } from 'react-test-renderer';
import { pausePlan, PauseReply, resumePlan, ServerError } from '@/api/server';
import { AuthError } from '@/auth/cognito';
import { resumedMessage, usePlanPause } from '@/features/usePlanPause';
import { mockAlert } from '@/test-support/alert';
import { renderHook } from '@/test-support/hooks';

jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  pausePlan: jest.fn(),
  resumePlan: jest.fn(),
}));
const mockLoadToday = jest.fn(async () => {});
const mockSignOut = jest.fn(async () => {});
jest.mock('@/state/store', () => ({
  useStore: () => ({ loadToday: mockLoadToday, signOut: mockSignOut }),
}));

const mockPause = pausePlan as jest.MockedFunction<typeof pausePlan>;
const mockResume = resumePlan as jest.MockedFunction<typeof resumePlan>;

// After a resume she sees the day her runs start again; from 10pm the server starts them a day later.
test.each([
  ['before 10pm: runs start tomorrow', '2026-12-01', '2026-11-30', 'Your runs start again on Tue 1 Dec.'],
  [
    'after 10pm: runs start the day after tomorrow, with the note',
    '2026-12-03',
    '2026-12-01',
    "Your runs start again on Thu 3 Dec. Tonight's 10pm watch update has already run, so they start a day later.",
  ],
  // [A7] across Melbourne's daylight-saving start (a 23-hour day).
  [
    'after 10pm across the daylight-saving start',
    '2026-10-05',
    '2026-10-03',
    "Your runs start again on Mon 5 Oct. Tonight's 10pm watch update has already run, so they start a day later.",
  ],
])('resumedMessage %s', (_when, resumedFrom, today, expected) => {
  expect(resumedMessage(resumedFrom, today, '2026-09-28')).toBe(expected);
});

// Paused before its first day, nothing moved: the plan starts on its first day, not on the resume day.
test('resumedMessage for a plan not started yet names its first day', () => {
  expect(resumedMessage('2026-12-03', '2026-12-01', '2026-12-07')).toBe('Your plan starts on Mon 7 Dec.');
});

// A resume that changed leg days its moved runs now sit next to names each one, by what happened to it.
test('resumedMessage names the leg days a moved run changed', () => {
  const legDays = { madeUpperCore: ['2026-12-03'], removed: ['2026-12-05', '2026-12-10'], alreadySent: [] };
  expect(resumedMessage('2026-12-01', '2026-11-30', '2026-09-28', legDays)).toBe(
    'Your runs start again on Tue 1 Dec. Your leg day on Thu 3 Dec is now upper body and core, as a moved run is ' +
      'next to it. Your leg days on Sat 5 Dec and Thu 10 Dec were taken off, as a moved run is next to them.',
  );
});

let result: { current: ReturnType<typeof usePlanPause> };
async function renderPause() {
  const onChanged = jest.fn();
  ({ result } = await renderHook(() => usePlanPause(onChanged)));
  return onChanged;
}

const pauseReply: PauseReply = { status: 'paused', pausedOn: '2026-11-30' };

let alert: ReturnType<typeof mockAlert>;
beforeEach(() => {
  jest.clearAllMocks();
  alert = mockAlert();
});
afterEach(() => alert.mockRestore());

// [A1] [A2] A pause or resume reaches the server, then Today and the calling screen reload.
test('a pause sends the chosen duration, then reloads Today and the screen, with no alert', async () => {
  mockPause.mockResolvedValueOnce(pauseReply);
  const onChanged = await renderPause();

  await act(() => result.current.pause('1week'));

  expect(mockPause).toHaveBeenCalledWith('1week');
  expect(mockLoadToday).toHaveBeenCalledTimes(1);
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(alert).not.toHaveBeenCalled();
});

test('a resume tells her the day her runs start again, then reloads', async () => {
  mockResume.mockResolvedValueOnce({
    status: 'active',
    today: '2026-12-01',
    resumedFrom: '2026-12-03',
    firstPlanDay: '2026-11-02',
  });
  const onChanged = await renderPause();

  await act(() => result.current.resume());

  expect(alert).toHaveBeenCalledWith('Plan resumed', resumedMessage('2026-12-03', '2026-12-01', '2026-11-02'));
  expect(mockLoadToday).toHaveBeenCalledTimes(1);
  expect(onChanged).toHaveBeenCalledTimes(1);
});

// [A3] [A4] [A5] Failures reload to show the truth: a refused change, and one whose reply may be lost after it saved.
test.each([
  ['pause', '409 refused', new ServerError(409), 'Your plan was already paused.'],
  ['resume', '409 refused', new ServerError(409), "Can't resume this plan from the app."],
  ['pause', 'server error', new ServerError(500), "Couldn't pause your plan. Try again."],
  ['resume', 'offline', new TypeError('Network request failed'), "Couldn't resume your plan. Try again."],
])('a %s that fails with %s shows its message, then reloads', async (action, _kind, error, message) => {
  (action === 'pause' ? mockPause : mockResume).mockRejectedValueOnce(error);
  const onChanged = await renderPause();

  await act(() => (action === 'pause' ? result.current.pause('2weeks') : result.current.resume()));

  expect(alert).toHaveBeenCalledWith(message);
  expect(mockLoadToday).toHaveBeenCalledTimes(1);
  expect(onChanged).toHaveBeenCalledTimes(1);
  expect(mockSignOut).not.toHaveBeenCalled();
  expect(result.current.busy).toBe(false);
});

test.each([
  ['a 403 (not her login)', new ServerError(403)],
  ['an expired login', new AuthError('signedOut', 'signed out')],
])('%s signs her out with no alert and no reload', async (_kind, error) => {
  mockResume.mockRejectedValueOnce(error);
  const onChanged = await renderPause();

  await act(() => result.current.resume());

  expect(mockSignOut).toHaveBeenCalledTimes(1);
  expect(alert).not.toHaveBeenCalled();
  expect(mockLoadToday).not.toHaveBeenCalled();
  expect(onChanged).not.toHaveBeenCalled();
});

// [A6] Busy while the call is out, so Resume and the sheet's confirm are disabled.
test('busy is true while the call is out and false once it settles', async () => {
  let settle!: (r: PauseReply) => void;
  mockPause.mockReturnValueOnce(new Promise((res) => (settle = res)));
  await renderPause();

  let call!: Promise<void>;
  act(() => {
    call = result.current.pause('until-resume');
  });
  expect(result.current.busy).toBe(true);

  await act(async () => {
    settle(pauseReply);
    await call;
  });
  expect(result.current.busy).toBe(false);
});
