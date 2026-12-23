import { act } from 'react-test-renderer';
import { AuthError, WRONG_CREDENTIALS } from '@/auth/cognito';
import { useAuthStep } from '@/auth/useAuthStep';
import { isConfigured } from '@/config';
import { renderHook } from '@/test-support/hooks';

jest.mock('@/config', () => ({ isConfigured: jest.fn() }));
const mockPush = jest.fn();
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));
const mockSetAuth = jest.fn();
jest.mock('@/state/store', () => ({ useStore: () => ({ setAuth: mockSetAuth }) }));

const mockIsConfigured = isConfigured as jest.MockedFunction<typeof isConfigured>;
beforeEach(() => {
  jest.clearAllMocks();
  mockIsConfigured.mockReturnValue(true);
});

// [A1] (P0) Verify logs in with pendingPassword and goes to onboarding; without it she's sent back to Login.
test('openCodeScreen remembers the email and password, then opens the sign-up code screen', async () => {
  const { result } = await renderHook(() => useAuthStep());

  act(() => result.current.openCodeScreen('friend@example.com', 'signup', 'long-enough-1'));

  const update = mockSetAuth.mock.calls[0][0];
  expect(update({ status: 'signedOut', email: '' })).toEqual({
    status: 'signedOut',
    email: 'friend@example.com',
    pendingPassword: 'long-enough-1',
  });
  expect(mockPush).toHaveBeenCalledWith({ pathname: '/login/verify', params: { purpose: 'signup' } });
});

// [A2] (P0) a refused sign-up shows its own message inline and the spinner stops.
test('a failed step shows its message and stops the spinner', async () => {
  const { result } = await renderHook(() => useAuthStep());

  await act(async () => {
    await result.current.attempt(async () => {
      throw new AuthError('wrongCredentials', WRONG_CREDENTIALS);
    });
  });

  expect(result.current.error).toBe(WRONG_CREDENTIALS);
  expect(result.current.loading).toBe(false);
});

// [A3] (P1) a new attempt clears the last error; a successful step leaves none.
test('a successful step after a failure clears the error', async () => {
  const { result } = await renderHook(() => useAuthStep());
  await act(async () => {
    await result.current.attempt(async () => {
      throw new AuthError('other', 'first');
    });
  });

  await act(async () => {
    await result.current.attempt(async () => {});
  });

  expect(result.current.error).toBeNull();
  expect(result.current.loading).toBe(false);
});

// [A4] (P1) an app build without the login settings never calls Cognito.
test('without the login settings the step never runs and says Cadence is not set up', async () => {
  mockIsConfigured.mockReturnValue(false);
  const { result } = await renderHook(() => useAuthStep());
  const step = jest.fn(async () => {});

  await act(async () => {
    await result.current.attempt(step);
  });

  expect(step).not.toHaveBeenCalled();
  expect(result.current.error).toBe("Cadence isn't set up yet.");
});
