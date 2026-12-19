import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import { ErrorBanner, SERVER_ERROR, Text } from '@/components';
import { ChevronRight, Dumbbell, Watch } from '@/components/icons';
import { fetchAccounts, type AccountService } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { ConnectedAccountSheet } from '@/features/ConnectedAccountSheet';
import { connectionLabel, onboardingAccountsState, SERVICE_NAMES } from '@/features/connectedAccounts';
import { OnboardingChrome } from '@/features/onboarding/OnboardingChrome';
import { useStore } from '@/state/store';
import { colors, radius as radii } from '@/theme';

const SERVICES: { service: AccountService; Icon: typeof Watch }[] = [
  { service: 'coros', Icon: Watch },
  { service: 'speediance', Icon: Dumbbell },
];

/**
 * Onboarding · Step 4 — Connect your accounts. Logins are signed in to and saved by the server before the plan build,
 * which needs COROS; Speediance (a Gym Monster) is optional: without it the plan is runs only. Already connected
 * ones show as such, so she can go straight on.
 */
export default function OnboardingAccounts() {
  const router = useRouter();
  const { onboarding } = useStore();
  const accounts = useServerData(fetchAccounts);
  const [open, setOpen] = useState<AccountService | null>(null);
  const { canBuild, runsOnly } = onboardingAccountsState(accounts.data);
  const strengthDropped = !!accounts.data && runsOnly && (onboarding.goal.strengthDaysPerWeek ?? 0) > 0;

  return (
    <OnboardingChrome
      step={4}
      title="Connect your accounts"
      subtitle="Cadence puts your runs on your COROS watch, and your strength workouts on your Gym Monster if you have one."
      ctaLabel="Build my plan"
      ctaDisabled={!canBuild}
      onContinue={() => router.replace({ pathname: '/generating', params: runsOnly ? { runsOnly: '1' } : {} })}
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
              <View style={styles.name}>
                <Text variant="cardTitle" weight="600">
                  {SERVICE_NAMES[service]}
                </Text>
                {service === 'speediance' ? (
                  <Text variant="meta" weight="500" color="textMuted">
                    Optional · for strength days
                  </Text>
                ) : null}
              </View>
              <Text variant="body" weight="500" color="textSecondary">
                {accounts.data ? connectionLabel(accounts.data[service]) : ''}
              </Text>
              <ChevronRight size={18} color={colors.textMuted} strokeWidth={2} />
            </Pressable>
          ))}
        </View>
      )}
      {strengthDropped ? (
        <Text variant="meta" weight="500" color="textSecondary" style={styles.note}>
          No Gym Monster connected: your plan will be runs only. You can add strength days later from Plan.
        </Text>
      ) : null}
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
  note: { marginTop: 14 },
  pressed: { opacity: 0.85 },
});
