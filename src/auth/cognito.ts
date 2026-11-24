import { cadenceConfig } from '@/config';

/**
 * Plain HTTPS calls to the Cognito login service (no Amplify). Never log a
 * request or reply body: they hold passwords and tokens.
 */

export type AuthErrorKind = 'wrongCredentials' | 'notConfirmed' | 'offline' | 'signedOut' | 'other';

/** A login failure, carrying the message the screens show. */
export class AuthError extends Error {
  constructor(
    readonly kind: AuthErrorKind,
    message: string,
  ) {
    super(message);
    this.name = 'AuthError';
  }
}

export const WRONG_CREDENTIALS = 'Incorrect email or password. Try again.';
export const SOMETHING_WENT_WRONG = 'Something went wrong. Try again.';
const TOO_MANY_TRIES = 'Too many tries. Wait a few minutes and try again.';

/** Cognito's error `__type` → what the screen shows. The one place this lives. */
const ERRORS: Record<string, { kind: AuthErrorKind; message: string | null }> = {
  NotAuthorizedException: { kind: 'wrongCredentials', message: WRONG_CREDENTIALS },
  // Normally hidden by prevent_user_existence_errors; same text so it never leaks who has an account.
  UserNotFoundException: { kind: 'wrongCredentials', message: WRONG_CREDENTIALS },
  UserNotConfirmedException: { kind: 'notConfirmed', message: 'Confirm your email first.' },
  UsernameExistsException: {
    kind: 'other',
    message: 'An account with this email already exists. Log in instead.',
  },
  // Cognito's own text lists the pool's password policy.
  InvalidPasswordException: { kind: 'other', message: null },
  CodeMismatchException: {
    kind: 'other',
    message: "That code isn't right. Check the email and try again.",
  },
  ExpiredCodeException: { kind: 'other', message: 'That code has expired. Tap Resend for a new one.' },
  LimitExceededException: { kind: 'other', message: TOO_MANY_TRIES },
  TooManyRequestsException: { kind: 'other', message: TOO_MANY_TRIES },
  InvalidParameterException: { kind: 'other', message: SOMETHING_WENT_WRONG },
};

export const OFFLINE_MESSAGE = "Can't reach Cadence. Check your connection.";

async function callCognito<T>(action: string, body: object): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`https://cognito-idp.${cadenceConfig.region}.amazonaws.com/`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/x-amz-json-1.1',
        'X-Amz-Target': `AWSCognitoIdentityProviderService.${action}`,
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new AuthError('offline', OFFLINE_MESSAGE);
  }
  const reply = await res.json().catch(() => ({}));
  if (res.ok) return reply as T;

  // `__type` can carry a prefix, e.g. `com.amazonaws...#NotAuthorizedException`.
  const type = String(reply.__type ?? '').split('#').pop() ?? '';
  const known = ERRORS[type];
  if (!known) throw new AuthError('other', SOMETHING_WENT_WRONG);
  throw new AuthError(known.kind, known.message ?? String(reply.message ?? SOMETHING_WENT_WRONG));
}

export interface Tokens {
  idToken: string;
  refreshToken: string;
  /** Seconds the ID token is valid for. */
  expiresIn: number;
}

interface AuthResult {
  AuthenticationResult?: { IdToken: string; RefreshToken?: string; ExpiresIn: number };
}

function readTokens(reply: AuthResult, refreshToken?: string): Tokens {
  const result = reply.AuthenticationResult;
  // No result means Cognito wants a challenge; the pool has none (MFA off), so treat it as a failure.
  if (!result) throw new AuthError('other', SOMETHING_WENT_WRONG);
  return {
    idToken: result.IdToken,
    refreshToken: result.RefreshToken ?? refreshToken ?? '',
    expiresIn: result.ExpiresIn,
  };
}

export async function signIn(email: string, password: string): Promise<Tokens> {
  const reply = await callCognito<AuthResult>('InitiateAuth', {
    AuthFlow: 'USER_PASSWORD_AUTH',
    ClientId: cadenceConfig.userPoolClientId,
    AuthParameters: { USERNAME: email, PASSWORD: password },
  });
  return readTokens(reply);
}

/** A fresh ID token; Cognito sends no new refresh token, so the old one is kept. */
export async function refresh(refreshToken: string): Promise<Tokens> {
  const reply = await callCognito<AuthResult>('InitiateAuth', {
    AuthFlow: 'REFRESH_TOKEN_AUTH',
    ClientId: cadenceConfig.userPoolClientId,
    AuthParameters: { REFRESH_TOKEN: refreshToken },
  });
  return readTokens(reply, refreshToken);
}

/** Creates an unconfirmed account; Cognito emails a code to confirm it. */
export async function signUp(email: string, password: string): Promise<void> {
  await callCognito('SignUp', {
    ClientId: cadenceConfig.userPoolClientId,
    Username: email,
    Password: password,
    UserAttributes: [{ Name: 'email', Value: email }],
  });
}

export async function confirmSignUp(email: string, code: string): Promise<void> {
  await callCognito('ConfirmSignUp', {
    ClientId: cadenceConfig.userPoolClientId,
    Username: email,
    ConfirmationCode: code,
  });
}

/** Emails a new code to confirm the account. */
export async function resendCode(email: string): Promise<void> {
  await callCognito('ResendConfirmationCode', {
    ClientId: cadenceConfig.userPoolClientId,
    Username: email,
  });
}

/** Emails a code to reset the password. An unknown email looks like it worked. */
export async function forgotPassword(email: string): Promise<void> {
  await callCognito('ForgotPassword', {
    ClientId: cadenceConfig.userPoolClientId,
    Username: email,
  });
}

export async function confirmForgotPassword(
  email: string,
  code: string,
  newPassword: string,
): Promise<void> {
  await callCognito('ConfirmForgotPassword', {
    ClientId: cadenceConfig.userPoolClientId,
    Username: email,
    ConfirmationCode: code,
    Password: newPassword,
  });
}
