import React from 'react';
import { StyleSheet, View } from 'react-native';
import { useRouter } from 'expo-router';
import { FieldLabel, SegmentedControl, Text } from '@/components';
import { OnboardingChrome } from '@/features/onboarding/OnboardingChrome';
import { StrengthChoices } from '@/features/StrengthChoices';
import { useStore } from '@/state/store';
import { DEFAULT_STRENGTH_GOAL } from '@/state/strengthGoal';
import type { OnboardingState } from '@/state/types';
import { DEFAULT_STRENGTH_SESSION_MINUTES, strengthDayChoices } from '@/state/weeklySplit';
import { spacing } from '@/theme';

/** Onboarding · Step 4 — Her strength goal, on its own screen so it's never missed. Continues to her accounts. */
export default function OnboardingStrength() {
  const router = useRouter();
  const { onboarding, setOnboarding } = useStore();
  const { goal } = onboarding;
  const runDays = goal.runDaysPerWeek ?? 4;
  const strengthDays = goal.strengthDaysPerWeek ?? 0;
  const setGoal = (patch: Partial<OnboardingState['goal']>) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, ...patch } }));

  return (
    <OnboardingChrome
      step={4}
      title="Your strength goal"
      subtitle="Do you want strength days alongside your runs?"
      ctaLabel="Continue"
      onContinue={() => router.push('/onboarding/accounts')}
    >
      <FieldLabel label="Strength days a week" />
      <SegmentedControl
        options={strengthDayChoices(runDays)}
        value={String(strengthDays)}
        onChange={(v) => setGoal({ strengthDaysPerWeek: Number(v) })}
      />
      <Text variant="meta" weight="500" color="textMuted" style={styles.note}>
        {strengthDays > 0
          ? 'Strength days need a Speediance Gym Monster.'
          : '0 means a runs-only plan. Strength days need a Speediance Gym Monster.'}
      </Text>
      {strengthDays > 0 ? (
        <View style={styles.choices}>
          <StrengthChoices
            runDays={runDays}
            goal={goal.strengthGoal ?? DEFAULT_STRENGTH_GOAL}
            onGoal={(strengthGoal) => setGoal({ strengthGoal })}
            sessionMinutes={goal.strengthSessionMinutes ?? DEFAULT_STRENGTH_SESSION_MINUTES}
            onSessionMinutes={(strengthSessionMinutes) => setGoal({ strengthSessionMinutes })}
          />
        </View>
      ) : null}
    </OnboardingChrome>
  );
}

const styles = StyleSheet.create({
  note: { marginTop: 8 },
  choices: { marginTop: spacing.xl },
});
