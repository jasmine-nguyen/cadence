import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Screen, ScreenScroll, Text, Button, TextField } from '@/components';
import { BrandMark } from '@/components/icons';
import {
  AuthError,
  forgotPassword,
  resendCode,
  signUp,
  SOMETHING_WENT_WRONG,
  WRONG_CREDENTIALS,
} from '@/auth/cognito';
import { isConfigured } from '@/config';
import { useStore } from '@/state/store';
import { spacing } from '@/theme';

type Purpose = 'signup' | 'reset';

/** Login, or sign-up after "Create account": email + password against the Cognito login. */
export default function Login() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const { setAuth, logIn } = useStore();

  const [mode, setMode] = useState<'login' | 'signup'>('login');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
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
      setError(e instanceof Error ? e.message : SOMETHING_WENT_WRONG);
    }
    setLoading(false);
  };

  /** The code screen, remembering the email (and the password to log in after confirming). */
  const openCodeScreen = (trimmed: string, purpose: Purpose, pendingPassword?: string) => {
    setAuth((a) => ({ ...a, email: trimmed, pendingPassword }));
    router.push({ pathname: '/login/verify', params: { purpose } });
  };

  const onContinue = () => {
    const trimmed = email.trim();
    if (!trimmed || !password) {
      setError(mode === 'login' ? WRONG_CREDENTIALS : 'Enter your email and a password.');
      return;
    }
    return attempt(async () => {
      if (mode === 'signup') {
        await signUp(trimmed, password);
        return openCodeScreen(trimmed, 'signup', password);
      }
      try {
        await logIn(trimmed, password);
        router.replace('/(tabs)');
      } catch (e) {
        if (!(e instanceof AuthError && e.kind === 'notConfirmed')) throw e;
        // Never confirmed: send a fresh code and confirm it now.
        await resendCode(trimmed);
        openCodeScreen(trimmed, 'signup', password);
      }
    });
  };

  const onForgot = () => {
    const trimmed = email.trim();
    if (!trimmed) {
      setError('Enter your email first.');
      return;
    }
    return attempt(async () => {
      await forgotPassword(trimmed);
      openCodeScreen(trimmed, 'reset');
    });
  };

  const switchMode = () => {
    setMode((m) => (m === 'login' ? 'signup' : 'login'));
    setError(null);
  };

  return (
    <Screen>
      <ScreenScroll contentContainerStyle={styles.scroll}>
        <View style={styles.brand}>
          <BrandMark size={66} />
          <Text variant="h1Large" style={styles.wordmark}>
            Cadence
          </Text>
          <Text variant="body" color="textSecondary" center style={styles.tagline}>
            Your running coach, one step at a time.
          </Text>
        </View>

        <View style={styles.form}>
          <TextField
            label="Email"
            value={email}
            onChangeText={(t) => {
              setEmail(t);
              setError(null);
            }}
            keyboardType="email-address"
            autoCapitalize="none"
            autoComplete="email"
            placeholder="you@email.com"
          />
          <TextField
            label="Password"
            value={password}
            onChangeText={(t) => {
              setPassword(t);
              setError(null);
            }}
            secure
            placeholder="••••••••"
            error={error ?? undefined}
          />
          {mode === 'login' && (
            <Pressable style={styles.forgot} hitSlop={8} onPress={onForgot} disabled={loading}>
              <Text variant="meta" weight="500" color="accentCyan">
                Forgot password?
              </Text>
            </Pressable>
          )}
          <Button
            label={mode === 'login' ? 'Continue' : 'Create account'}
            onPress={onContinue}
            loading={loading}
            style={styles.cta}
          />
        </View>
      </ScreenScroll>

      <View style={[styles.footer, { paddingBottom: insets.bottom + 12 }]}>
        <Text variant="bodySmall" color="textSecondary">
          {mode === 'login' ? 'New here? ' : 'Have an account? '}
        </Text>
        <Pressable hitSlop={8} onPress={switchMode}>
          <Text variant="bodySmall" weight="600" color="accentCyan">
            {mode === 'login' ? 'Create account' : 'Log in'}
          </Text>
        </Pressable>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  scroll: {
    paddingHorizontal: 32,
    paddingTop: 60,
    paddingBottom: 90,
  },
  brand: { alignItems: 'center' },
  wordmark: { marginTop: 22 },
  tagline: { marginTop: 10 },
  form: { marginTop: 44, gap: 14 },
  forgot: { alignSelf: 'flex-end' },
  cta: { marginTop: 4 },
  footer: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    flexDirection: 'row',
    justifyContent: 'center',
    alignItems: 'center',
    paddingTop: spacing.md,
  },
});
