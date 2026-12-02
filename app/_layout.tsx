import React, { useCallback, useEffect } from 'react';
import { DarkTheme, Stack, ThemeProvider, useRouter, useSegments } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { SafeAreaProvider } from 'react-native-safe-area-context';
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

/** Back to Login whenever the login ends while a tab is showing (Sign out, refused account, expired login). */
function SignedOutRedirect() {
  const { auth } = useStore();
  const segments = useSegments();
  const router = useRouter();
  const onTabs = segments[0] === '(tabs)';

  useEffect(() => {
    if (auth.status === 'signedOut' && onTabs) router.replace('/login');
  }, [auth.status, onTabs, router]);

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

export default function RootLayout() {
  return (
    <SafeAreaProvider>
      <StoreProvider>
        <SignedOutRedirect />
        <ReminderTapRedirect />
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
      </StoreProvider>
    </SafeAreaProvider>
  );
}
