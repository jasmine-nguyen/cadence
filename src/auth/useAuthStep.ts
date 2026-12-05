import { useState } from 'react';
import { useRouter } from 'expo-router';
import { errorMessage } from '@/auth/cognito';
import { isConfigured } from '@/config';
import { useStore } from '@/state/store';

export type CodePurpose = 'signup' | 'reset';

/** The login screens' shared step: spinner, inline error, and the hop to the emailed-code screen. */
export function useAuthStep() {
  const router = useRouter();
  const { setAuth } = useStore();
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  /** Runs one Cognito step with the spinner, showing any failure as the inline error. */
  const attempt = async (step: () => Promise<void>) => {
    if (!isConfigured()) {
      setError("Cadence isn't set up yet.");
      return;
    }
    setError(null);
    setLoading(true);
    try {
      await step();
    } catch (e) {
      setError(errorMessage(e));
    }
    setLoading(false);
  };

  /** The code screen, remembering the email (and the password to log in after confirming). */
  const openCodeScreen = (email: string, purpose: CodePurpose, pendingPassword?: string) => {
    setAuth((a) => ({ ...a, email, pendingPassword }));
    router.push({ pathname: '/login/verify', params: { purpose } });
  };

  return { error, setError, loading, attempt, openCodeScreen };
}
