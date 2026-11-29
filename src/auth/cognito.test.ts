import {
  confirmForgotPassword,
  confirmSignUp,
  OFFLINE_MESSAGE,
  resendCode,
  signIn,
  SOMETHING_WENT_WRONG,
  WRONG_CREDENTIALS,
} from '@/auth/cognito';

jest.mock('@/config', () => ({
  cadenceConfig: {
    region: 'ap-southeast-2',
    userPoolClientId: 'test-client',
    apiUrl: '',
    userPoolId: 'ap-southeast-2_test',
  },
}));

// Fetch may be undefined in the test environment, so assign it directly and put it back after.
const realFetch = globalThis.fetch;

function replyWith(status: number, body: object) {
  const fake = jest.fn().mockResolvedValue({ ok: status < 400, json: async () => body });
  globalThis.fetch = fake as unknown as typeof fetch;
  return fake;
}

function failToConnect() {
  globalThis.fetch = jest.fn().mockRejectedValue(new TypeError('Network request failed')) as unknown as typeof fetch;
}

afterEach(() => {
  globalThis.fetch = realFetch;
});

const WRONG_CODE = "That code isn't right. Check the email and try again.";

describe('login error messages', () => {
  const signInCall = () => signIn('jas@example.com', 'secret-pass');
  const confirmSignUpCall = () => confirmSignUp('jas@example.com', '123456');
  const confirmForgotCall = () => confirmForgotPassword('jas@example.com', '123456', 'new-pass-1');
  const resendCall = () => resendCode('jas@example.com');

  test.each([
    ['wrong password', signInCall, () => replyWith(400, { __type: 'NotAuthorizedException' }), 'wrongCredentials', WRONG_CREDENTIALS],
    ['unknown account looks like a wrong password', signInCall, () => replyWith(400, { __type: 'UserNotFoundException' }), 'wrongCredentials', WRONG_CREDENTIALS],
    ['account not confirmed', signInCall, () => replyWith(400, { __type: 'UserNotConfirmedException' }), 'notConfirmed', 'Confirm your email first.'],
    ['wrong sign-up code', confirmSignUpCall, () => replyWith(400, { __type: 'CodeMismatchException' }), 'other', WRONG_CODE],
    ['expired sign-up code', confirmSignUpCall, () => replyWith(400, { __type: 'ExpiredCodeException' }), 'other', 'That code has expired. Tap Resend for a new one.'],
    ['wrong password-reset code', confirmForgotCall, () => replyWith(400, { __type: 'CodeMismatchException' }), 'other', WRONG_CODE],
    ['prefixed error type is still recognised', confirmSignUpCall, () => replyWith(400, { __type: 'com.amazonaws.cognito.identity.idp.model#CodeMismatchException' }), 'other', WRONG_CODE],
    ['too many resend tries', resendCall, () => replyWith(400, { __type: 'LimitExceededException' }), 'other', 'Too many tries. Wait a few minutes and try again.'],
    ['weak new password shows the pool policy', confirmForgotCall, () => replyWith(400, { __type: 'InvalidPasswordException', message: 'Password must have numeric characters' }), 'other', 'Password must have numeric characters'],
    ['unknown error type', signInCall, () => replyWith(400, { __type: 'SomethingNewException' }), 'other', SOMETHING_WENT_WRONG],
    ['ok reply without tokens', signInCall, () => replyWith(200, {}), 'other', SOMETHING_WENT_WRONG],
    ['no connection', signInCall, failToConnect, 'offline', OFFLINE_MESSAGE],
  ] as const)('%s shows the right message', async (_label, call, arrange, kind, message) => {
    arrange();
    await expect(call()).rejects.toMatchObject({ name: 'AuthError', kind, message });
  });
});

test('signIn returns the tokens from a successful Cognito login', async () => {
  const fake = replyWith(200, {
    AuthenticationResult: { IdToken: 'id-token', RefreshToken: 'refresh-token', ExpiresIn: 3600 },
  });

  await expect(signIn('jas@example.com', 'secret-pass')).resolves.toEqual({
    idToken: 'id-token',
    refreshToken: 'refresh-token',
    expiresIn: 3600,
  });

  const [url, init] = fake.mock.calls[0];
  expect(url).toBe('https://cognito-idp.ap-southeast-2.amazonaws.com/');
  expect(init.headers['X-Amz-Target']).toBe('AWSCognitoIdentityProviderService.InitiateAuth');
  expect(JSON.parse(init.body)).toMatchObject({
    ClientId: 'test-client',
    AuthFlow: 'USER_PASSWORD_AUTH',
    AuthParameters: { USERNAME: 'jas@example.com', PASSWORD: 'secret-pass' },
  });
});
