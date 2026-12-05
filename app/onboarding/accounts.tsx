import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import { ErrorBanner, SERVER_ERROR, Text } from '@/components';
import { ChevronRight, Dumbbell, Watch } from '@/components/icons';
import { fetchAccounts, type AccountService } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { ConnectedAccountSheet } from '@/features/ConnectedAccountSheet';
import { connectionLabel, SERVICE_NAMES } from '@/features/connectedAccounts';
import { OnboardingChrome } from '@/features/onboarding/OnboardingChrome';
import { colors, radius as radii } from '@/theme';

const SERVICES: { service: AccountService; Icon: typeof Watch }[] = [
  { service: 'coros', Icon: Watch },
  { service: 'speediance', Icon: Dumbbell },
];

/**
 * Onboarding · Step 4 — Connect your accounts. Both logins are signed in to and saved by the server before the
 * plan build (which refuses to start without them); already connected ones show as such, so she can go straight on.
 */
export default function OnboardingAccounts() {
  const router = useRouter();
  const accounts = useServerData(fetchAccounts);
  const [open, setOpen] = useState<AccountService | null>(null);
  const bothConnected = !!accounts.data?.coros.connected && !!accounts.data?.speediance.connected;

  return (
    <OnboardingChrome
      step={4}
      title="Connect your accounts"
      subtitle="Cadence puts your runs on your COROS watch and your strength workouts on your Gym Monster."
      ctaLabel="Build my plan"
      ctaDisabled={!bothConnected}
      onContinue={() => router.replace('/generating')}
    >
      {accounts.error && !accounts.data ? (
        <ErrorBanner {...SERVER_ERROR} onRetry={accounts.reload} />
      ) : (
        <View style={styles.list}>
          {SERVICES.map(({ service, Icon }) => (
            <Pressable
              key={service}
              accessibilityRole="button"
              disabled={!accounts.data}
              onPress={() => setOpen(service)}
              style={({ pressed }) => [styles.card, pressed && styles.pressed]}
            >
              <Icon size={22} color={colors.accentGreen} strokeWidth={1.8} />
              <Text variant="cardTitle" weight="600" style={styles.name}>
                {SERVICE_NAMES[service]}
              </Text>
              <Text variant="body" weight="500" color="textSecondary">
                {accounts.data ? connectionLabel(accounts.data[service]) : ''}
              </Text>
              <ChevronRight size={18} color={colors.textMuted} strokeWidth={2} />
            </Pressable>
          ))}
        </View>
      )}
      <ConnectedAccountSheet
        service={open}
        connected={open !== null && !!accounts.data?.[open].connected}
        onDismiss={() => setOpen(null)}
        onSaved={() => {
          setOpen(null);
          accounts.reload();
        }}
      />
    </OnboardingChrome>
  );
}

const styles = StyleSheet.create({
  list: { gap: 11 },
  card: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 14,
    borderRadius: radii.card,
    borderWidth: 1,
    borderColor: colors.stroke,
    padding: 16,
  },
  name: { flex: 1 },
  pressed: { opacity: 0.85 },
});
