import React, { useCallback, useEffect } from 'react';
import { DarkTheme, Stack, ThemeProvider, useRouter, useSegments } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';
import { shouldGoToLogin } from '@/auth/signedOutRedirect';
import { HealthPeriodSyncProvider } from '@/features/useHealthPeriodSync';
import { useReminderTap } from '@/notifications/pushRegistration';
import { StoreProvider, useStore } from '@/state/store';
import { colors } from '@/theme';

/** Tokyo Night navigation theme so stack transitions never flash white. */
const navTheme = {
  ...DarkTheme,
  colors: {
    ...DarkTheme.colors,
    background: colors.bg,
    card: colors.bgElevated,
    text: colors.text,
    border: colors.stroke,
    primary: colors.accentCyan,
    notification: colors.red,
  },
};

/**
 * Back to Login whenever the login ends on any screen past the start screen (Sign out, refused account, expired
 * login), closing modals first so nothing signed-in stays underneath.
 */
function SignedOutRedirect() {
  const { auth } = useStore();
  const segments = useSegments();
  const router = useRouter();
  const goToLogin = shouldGoToLogin(segments, auth.status);

  useEffect(() => {
    if (!goToLogin) return;
    if (router.canDismiss()) router.dismissAll();
    router.replace('/login');
  }, [goToLogin, router]);

  return null;
}

/** A tapped reminder opens Today once she's signed in and the start screen has redirected (a cold start too). */
function ReminderTapRedirect() {
  const { auth } = useStore();
  const segments = useSegments();
  const router = useRouter();
  const pastStart = segments[0] !== undefined && segments[0] !== 'login';
  const open = useCallback((route: '/(tabs)') => router.push(route), [router]);
  useReminderTap(auth.status === 'signedIn' && pastStart, open);
  return null;
}

/** Her Apple Health period starts sync while she's signed in, whichever screen is open (Settings reads the result). */
function HealthPeriodSync({ children }: { children: React.ReactNode }) {
  const { auth } = useStore();
  return <HealthPeriodSyncProvider enabled={auth.status === 'signedIn'}>{children}</HealthPeriodSyncProvider>;
}

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <StoreProvider>
        <SignedOutRedirect />
        <ReminderTapRedirect />
        <HealthPeriodSync>
          <ThemeProvider value={navTheme}>
            <StatusBar style="light" />
            <Stack
              screenOptions={{
                headerShown: false,
                contentStyle: { backgroundColor: colors.bg },
                // Every screen change cross-fades, matching the tab switches.
                animation: 'fade',
              }}
            >
              <Stack.Screen name="index" />
              <Stack.Screen name="login" />
              <Stack.Screen name="onboarding" />
              <Stack.Screen name="generating" />
              <Stack.Screen name="(tabs)" />
              <Stack.Screen name="workout" />
              <Stack.Screen name="activity" />
              <Stack.Screen name="feedback" options={{ presentation: 'transparentModal' }} />
              {/* iOS page sheets always slide up and ignore `animation`; full-screen modals honour the fade. */}
              <Stack.Screen name="checkin" options={{ presentation: 'fullScreenModal' }} />
              <Stack.Screen name="plan-complete" options={{ presentation: 'fullScreenModal' }} />
            </Stack>
          </ThemeProvider>
        </HealthPeriodSync>
      </StoreProvider>
    </SafeAreaProvider>
  );
}
