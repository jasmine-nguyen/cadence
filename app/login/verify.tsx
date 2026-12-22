import React, { useEffect, useRef, useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { Screen, FooterScreen, Text, Button, BackButton, CodeInput, TextField } from '@/components';
import { Lock } from '@/components/icons';
import {
  confirmForgotPassword,
  isOffline,
  confirmSignUp,
  forgotPassword,
  resendCode,
  errorMessage,
} from '@/auth/cognito';
import { restoreSession } from '@/auth/session';
import { useStore } from '@/state/store';
import { colors, spacing } from '@/theme';

const CODE_LENGTH = 6;
const RESEND_SECONDS = 24;

/**
 * The emailed code: confirms a new or never-confirmed account (`purpose=signup`, then onboarding) or, with a new
 * password, resets one (`purpose=reset`). Logging in never asks for it (MFA is off).
 */
export default function Verify() {
  const router = useRouter();
  const { purpose } = useLocalSearchParams<{ purpose?: 'signup' | 'reset' }>();
  const reset = purpose === 'reset';
  const { auth, setAuth, logIn, checkAccount, setReplacePlan } = useStore();
  const { email, pendingPassword } = auth;

  const [code, setCode] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [countdown, setCountdown] = useState(RESEND_SECONDS);
  const [verifying, setVerifying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // A code works once: a retry after a failed login must not send it again.
  const codeUsed = useRef(false);

  useEffect(() => {
    if (countdown <= 0) return;
    const id = setInterval(() => setCountdown((c) => Math.max(0, c - 1)), 1000);
    return () => clearInterval(id);
  }, [countdown]);

  const showError = (e: unknown) => setError(errorMessage(e));

  const onVerify = async () => {
    setError(null);
    setVerifying(true);
    try {
      if (reset) {
        if (!codeUsed.current) await confirmForgotPassword(email, code, newPassword);
        codeUsed.current = true;
        await logIn(email, newPassword);
        router.replace('/(tabs)');
        return;
      }
      if (!codeUsed.current) await confirmSignUp(email, code);
      codeUsed.current = true;
      // No password to hand (the app was restarted): she logs in herself.
      if (!pendingPassword) {
        router.replace('/login');
        return;
      }
      try {
        await logIn(email, pendingPassword, { keepLoginOffline: true });
      } catch (e) {
        // Logged in but offline for the account check: onboarding doesn't need the server yet. Only her own
        // login counts: one left by someone else on this phone must not open their account.
        if (!isOffline(e) || (await restoreSession())?.email !== email) throw e;
        setAuth({ status: 'signedIn', email });
        // Her first /me creates her account on the server, which saving her logins in step 4 needs.
        void checkAccount({ untilOnline: true });
      }
      setReplacePlan(false); // a new sign-up's first plan never replaces one
      router.replace('/onboarding');
    } catch (e) {
      showError(e);
      setVerifying(false);
    }
  };

  const onResend = async () => {
    setError(null);
    setCountdown(RESEND_SECONDS);
    try {
      await (reset ? forgotPassword(email) : resendCode(email));
    } catch (e) {
      showError(e);
    }
  };

  const mmss = `0:${String(countdown).padStart(2, '0')}`;
  const ready = code.length === CODE_LENGTH && (!reset || newPassword.length > 0);

  return (
    <Screen>
      {/* The body scrolls and the Verify button sits above the number pad, never over the fields. */}
      <FooterScreen
        header={
          <View style={styles.header}>
            <BackButton />
          </View>
        }
        contentContainerStyle={styles.body}
        footer={
          <View style={styles.footer}>
            <Button label="Verify" onPress={onVerify} loading={verifying} disabled={!ready} />
          </View>
        }
      >
        <View style={styles.lockTile}>
          <Lock size={28} color={colors.accentCyan} strokeWidth={1.9} />
        </View>
        <Text variant="h1" center style={styles.title}>
          Verify it's you
        </Text>
        <Text variant="body" color="textSecondary" center>
          We sent a 6-digit code to
        </Text>
        <Text variant="body" weight="600" center>
          {email}
        </Text>

        <View style={styles.codeWrap}>
          <CodeInput
            length={CODE_LENGTH}
            value={code}
            onChange={(c) => {
              setCode(c);
              setError(null);
            }}
          />
        </View>

        {error && (
          <Text variant="bodySmall" color="red" center style={styles.error}>
            {error}
          </Text>
        )}

        {reset && (
          <View style={styles.newPassword}>
            <TextField
              label="New password"
              value={newPassword}
              onChangeText={(t) => {
                setNewPassword(t);
                setError(null);
              }}
              secure
              placeholder="••••••••"
            />
          </View>
        )}

        <Pressable
          hitSlop={8}
          disabled={countdown > 0}
          onPress={onResend}
          style={styles.resend}
        >
          <Text variant="bodySmall" color="textMuted" center>
            Resend code in{' '}
            {countdown > 0 ? (
              <Text variant="bodySmall" color="textSecondary">
                {mmss}
              </Text>
            ) : (
              <Text variant="bodySmall" weight="600" color="accentCyan">
                Resend now
              </Text>
            )}
          </Text>
        </Pressable>
      </FooterScreen>
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: { paddingHorizontal: 26, paddingTop: 14 },
  body: { paddingHorizontal: 32, paddingTop: 44, alignItems: 'center' },
  lockTile: {
    width: 60,
    height: 60,
    borderRadius: 16,
    backgroundColor: colors.cardInset,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 24,
  },
  title: { marginBottom: 10 },
  codeWrap: { marginTop: 36 },
  error: { marginTop: 14 },
  newPassword: { marginTop: 22, alignSelf: 'stretch' },
  resend: { marginTop: 26 },
  footer: {
    paddingHorizontal: 32,
    paddingTop: spacing.md,
    paddingBottom: 12,
  },
});
