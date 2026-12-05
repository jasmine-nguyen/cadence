import React, { useState } from 'react';
import { View, StyleSheet } from 'react-native';
import { Screen, ScreenScroll, Text, Button, BackButton, TextField, useTopRightClearance } from '@/components';
import { signUp } from '@/auth/cognito';
import { checkSignUpForm, PASSWORD_RULES } from '@/auth/signUpForm';
import { useAuthStep } from '@/auth/useAuthStep';

/** Create account: invited emails only (the login service refuses others), then the emailed code. */
export default function SignUp() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const { error, setError, loading, attempt, openCodeScreen } = useAuthStep();
  const clearance = useTopRightClearance();

  const edit = (set: (t: string) => void) => (t: string) => {
    set(t);
    setError(null);
  };

  const onCreate = () => {
    const problem = checkSignUpForm(email, password, confirm);
    if (problem) {
      setError(problem);
      return;
    }
    const trimmed = email.trim();
    return attempt(async () => {
      await signUp(trimmed, password);
      openCodeScreen(trimmed, 'signup', password);
    });
  };

  return (
    <Screen>
      <ScreenScroll contentContainerStyle={styles.scroll} keepEndAboveKeyboard>
        <BackButton />
        <View style={clearance}>
          <Text variant="h1" style={styles.title}>
            Create account
          </Text>
          <Text variant="body" color="textSecondary">
            Cadence is invite-only. Use the email you were invited with.
          </Text>
        </View>

        <View style={styles.form}>
          <Text variant="meta" color="textSecondary">
            Password: {PASSWORD_RULES}
          </Text>
          <TextField
            label="Email"
            value={email}
            onChangeText={edit(setEmail)}
            keyboardType="email-address"
            autoCapitalize="none"
            autoComplete="email"
            placeholder="you@email.com"
          />
          <TextField
            label="Password"
            value={password}
            onChangeText={edit(setPassword)}
            secure
            placeholder="••••••••"
          />
          <TextField
            label="Confirm password"
            value={confirm}
            onChangeText={edit(setConfirm)}
            secure
            placeholder="••••••••"
            error={error ?? undefined}
          />
          <Button label="Create account" onPress={onCreate} loading={loading} style={styles.cta} />
        </View>
      </ScreenScroll>
    </Screen>
  );
}

const styles = StyleSheet.create({
  scroll: {
    paddingHorizontal: 32,
    paddingTop: 14,
    paddingBottom: 32,
  },
  title: { marginTop: 28, marginBottom: 10 },
  form: { marginTop: 32, gap: 14 },
  cta: { marginTop: 4 },
});
