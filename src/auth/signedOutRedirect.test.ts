import { shouldGoToLogin } from '@/auth/signedOutRedirect';

// A login refused or ended on any screen (a modal, onboarding, a detail page) goes back to Login, not only on the tabs.
test.each([
  [['(tabs)'], 'signedOut', true],
  [['checkin'], 'signedOut', true],
  [['generating'], 'signedOut', true],
  [['workout'], 'signedOut', true],
  [['activity', '[id]'], 'signedOut', true],
  [['feedback'], 'signedOut', true],
  [['onboarding', 'accounts'], 'signedOut', true],
  [['plan-complete'], 'signedOut', true],
  [[], 'signedOut', false],
  [['login'], 'signedOut', false],
  [['login', 'verify'], 'signedOut', false],
  [['checkin'], 'signedIn', false],
  [['(tabs)'], 'checking', false],
] as const)('shouldGoToLogin(%j, %s) is %s', (segments, status, expected) => {
  expect(shouldGoToLogin(segments, status)).toBe(expected);
});
