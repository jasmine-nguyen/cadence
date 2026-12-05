import {
  confirmForgotPassword,
  confirmSignUp,
  forgotPassword,
  NOT_INVITED,
  OFFLINE_MESSAGE,
  refresh,
  resendCode,
  signIn,
  signUp,
  SOMETHING_WENT_WRONG,
  WRONG_CREDENTIALS,
} from '@/auth/cognito';
import { failToConnect, replyWith, replyWithoutJson, restoreFetch } from '@/test-support/cognito';

jest.mock('@/config', () => require('@/test-support/cognito').testConfigModule);

afterEach(restoreFetch);

const WRONG_CODE = "That code isn't right. Check the email and try again.";
const TOO_MANY_TRIES = 'Too many tries. Wait a few minutes and try again.';

describe('login error messages', () => {
  const signInCall = () => signIn('jas@example.com', 'secret-pass');
  const confirmSignUpCall = () => confirmSignUp('jas@example.com', '123456');
  const confirmForgotCall = () => confirmForgotPassword('jas@example.com', '123456', 'new-pass-1');
  const resendCall = () => resendCode('jas@example.com');
  const forgotCall = () => forgotPassword('jas@example.com');
  const signUpCall = () => signUp('friend@example.com', 'long-enough-1');

  test.each([
    ['wrong password', signInCall, () => replyWith(400, { __type: 'NotAuthorizedException' }), 'wrongCredentials', WRONG_CREDENTIALS],
    ['unknown account looks like a wrong password', signInCall, () => replyWith(400, { __type: 'UserNotFoundException' }), 'wrongCredentials', WRONG_CREDENTIALS],
    ['account not confirmed', signInCall, () => replyWith(400, { __type: 'UserNotConfirmedException' }), 'notConfirmed', 'Confirm your email first.'],
    ['wrong sign-up code', confirmSignUpCall, () => replyWith(400, { __type: 'CodeMismatchException' }), 'other', WRONG_CODE],
    ['expired sign-up code', confirmSignUpCall, () => replyWith(400, { __type: 'ExpiredCodeException' }), 'other', 'That code has expired. Tap Resend for a new one.'],
    ['wrong password-reset code', confirmForgotCall, () => replyWith(400, { __type: 'CodeMismatchException' }), 'other', WRONG_CODE],
    ['prefixed error type is still recognised', confirmSignUpCall, () => replyWith(400, { __type: 'com.amazonaws.cognito.identity.idp.model#CodeMismatchException' }), 'other', WRONG_CODE],
    ['too many resend tries', resendCall, () => replyWith(400, { __type: 'LimitExceededException' }), 'other', TOO_MANY_TRIES],
    ['weak new password shows the pool policy', confirmForgotCall, () => replyWith(400, { __type: 'InvalidPasswordException', message: 'Password must have numeric characters' }), 'other', 'Password must have numeric characters'],
    ['unknown error type', signInCall, () => replyWith(400, { __type: 'SomethingNewException' }), 'other', SOMETHING_WENT_WRONG],
    ['ok reply without tokens', signInCall, () => replyWith(200, {}), 'other', SOMETHING_WENT_WRONG],
    ['no connection', signInCall, failToConnect, 'offline', OFFLINE_MESSAGE],
    //forgotPassword is a public login call nothing else exercises.
    ['too many password-reset requests', forgotCall, () => replyWith(400, { __type: 'TooManyRequestsException' }), 'other', TOO_MANY_TRIES],
    ['email already has an account', signUpCall, () => replyWith(400, { __type: 'UsernameExistsException' }), 'other', 'An account with this email already exists. Log in instead.'],
    //Cognito wraps the pre-sign-up trigger's refusal in its own message.
    ['email not on the invite list', signUpCall, () => replyWith(400, { __type: 'UserLambdaValidationException', message: 'PreSignUp failed with error not invited.' }), 'notInvited', NOT_INVITED],
    //any other trigger failure never echoes Cognito's text.
    ['sign-up check unavailable', signUpCall, () => replyWith(400, { __type: 'UserLambdaValidationException', message: 'PreSignUp failed with error sign-up unavailable.' }), 'other', SOMETHING_WENT_WRONG],
    ['weak sign-up password shows the pool policy', signUpCall, () => replyWith(400, { __type: 'InvalidPasswordException', message: 'Password must have numeric characters' }), 'other', 'Password must have numeric characters'],
    //InvalidPasswordException with no message of its own falls back to the generic text.
    ['weak password without a policy message', confirmForgotCall, () => replyWith(400, { __type: 'InvalidPasswordException' }), 'other', SOMETHING_WENT_WRONG],
    //an error reply that isn't JSON still gives the generic text, not a crash.
    ['error reply that is not JSON', signInCall, () => replyWithoutJson(502), 'other', SOMETHING_WENT_WRONG],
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

test('signUp creates the account with the email as both username and email attribute', async () => {
  const fake = replyWith(200, { UserConfirmed: false, UserSub: 'new-sub' });

  await expect(signUp('friend@example.com', 'long-enough-1')).resolves.toBeUndefined();

  const [, init] = fake.mock.calls[0];
  expect(init.headers['X-Amz-Target']).toBe('AWSCognitoIdentityProviderService.SignUp');
  expect(JSON.parse(init.body)).toEqual({
    ClientId: 'test-client',
    Username: 'friend@example.com',
    Password: 'long-enough-1',
    UserAttributes: [{ Name: 'email', Value: 'friend@example.com' }],
  });
});

//Cognito sends no new refresh token on refresh: the old one must be kept, or the next launch logs Jas out.
test('refresh keeps the stored refresh token and sends it with the refresh flow', async () => {
  const fake = replyWith(200, { AuthenticationResult: { IdToken: 'new-id-token', ExpiresIn: 3600 } });

  await expect(refresh('stored-refresh-token')).resolves.toEqual({
    idToken: 'new-id-token',
    refreshToken: 'stored-refresh-token',
    expiresIn: 3600,
  });

  expect(JSON.parse(fake.mock.calls[0][1].body)).toMatchObject({
    ClientId: 'test-client',
    AuthFlow: 'REFRESH_TOKEN_AUTH',
    AuthParameters: { REFRESH_TOKEN: 'stored-refresh-token' },
  });
});
