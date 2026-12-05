/** Matches the user pool's `password_policy.minimum_length` (infra/main/api.tf). */
export const PASSWORD_MIN_LENGTH = 10;

/** Shown above the fields, before she types. */
export const PASSWORD_RULES = `At least ${PASSWORD_MIN_LENGTH} characters.`;

/** The Create account form's first problem, or null when it can be sent to Cognito. */
export function checkSignUpForm(email: string, password: string, confirm: string): string | null {
  if (!email.trim()) return 'Enter your email.';
  if (password.length < PASSWORD_MIN_LENGTH) return `Use at least ${PASSWORD_MIN_LENGTH} characters.`;
  if (password !== confirm) return "Passwords don't match.";
  return null;
}
