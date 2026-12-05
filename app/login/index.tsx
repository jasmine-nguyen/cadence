import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import { Screen, ScreenScroll, Text, Button, TextField } from '@/components';
import { BrandMark } from '@/components/icons';
import { AuthError, forgotPassword, resendCode, WRONG_CREDENTIALS } from '@/auth/cognito';
import { useAuthStep } from '@/auth/useAuthStep';
import { useStore } from '@/state/store';

/** Login: email + password against the Cognito login (invited people create their own account). */
export default function Login() {
  const router = useRouter();
  const { logIn } = useStore();

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const { error, setError, loading, attempt, openCodeScreen } = useAuthStep();

  const onContinue = () => {
    const trimmed = email.trim();
    if (!trimmed || !password) {
      setError(WRONG_CREDENTIALS);
      return;
    }
    return attempt(async () => {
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

  return (
    <Screen>
      <ScreenScroll contentContainerStyle={styles.scroll} keepEndAboveKeyboard>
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
          <Pressable style={styles.forgot} hitSlop={8} onPress={onForgot} disabled={loading}>
            <Text variant="meta" weight="500" color="accentCyan">
              Forgot password?
            </Text>
          </Pressable>
          <Button label="Continue" onPress={onContinue} loading={loading} style={styles.cta} />
          <Pressable
            style={styles.createAccount}
            hitSlop={8}
            onPress={() => router.push('/login/signup')}
            disabled={loading}
          >
            <Text variant="meta" color="textSecondary" center>
              New here?{' '}
              <Text variant="meta" weight="500" color="accentCyan">
                Create account
              </Text>
            </Text>
          </Pressable>
        </View>
      </ScreenScroll>
    </Screen>
  );
}

const styles = StyleSheet.create({
  scroll: {
    paddingHorizontal: 32,
    paddingTop: 60,
    paddingBottom: 32,
  },
  brand: { alignItems: 'center' },
  wordmark: { marginTop: 22 },
  tagline: { marginTop: 10 },
  form: { marginTop: 44, gap: 14 },
  forgot: { alignSelf: 'flex-end' },
  cta: { marginTop: 4 },
  createAccount: { alignSelf: 'center', marginTop: 6 },
});
