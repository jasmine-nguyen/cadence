import { checkSignUpForm } from '@/auth/signUpForm';

describe('create account form', () => {
  test.each([
    ['no email', '', 'long-enough-1', 'long-enough-1', 'Enter your email.'],
    ['only spaces for email', '   ', 'long-enough-1', 'long-enough-1', 'Enter your email.'],
    ['password one character short of 10', 'friend@example.com', '123456789', '123456789', 'Use at least 10 characters.'],
    ['passwords differ', 'friend@example.com', 'long-enough-1', 'long-enough-2', "Passwords don't match."],
    ['exactly 10 characters and matching', 'friend@example.com', '1234567890', '1234567890', null],
  ])('%s', (_label, email, password, confirm, expected) => {
    expect(checkSignUpForm(email, password, confirm)).toBe(expected);
  });
});
