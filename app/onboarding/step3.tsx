import React, { useState } from 'react';
import { Pressable, View, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import { ValueField, FieldLabel, OptionCard, SegmentedControl, Text } from '@/components';
import { Zap, Activity, Clock } from '@/components/icons';
import { OnboardingChrome } from '@/features/onboarding/OnboardingChrome';
import {
  estimateWarning,
  goalDateOptions,
  NO_GOAL_DATE,
  useGoalEstimate,
} from '@/features/onboarding/goalEstimate';
import { PickListSheet } from '@/features/PickListSheet';
import { dayMonth } from '@/state/dates';
import { useStore } from '@/state/store';
import { GoalType } from '@/state/types';
import {
  DEFAULT_PROGRESSION,
  Progression,
  PROGRESSION_CHOICES,
  RUN_CAP_CHOICES,
  runCapChoice,
  runCapFromChoice,
} from '@/state/planProgression';
import { MAX_TRAINING_DAYS, runDayChoices, strengthDayChoices } from '@/state/weeklySplit';
import { spacing } from '@/theme';

type GoalDef = {
  value: GoalType;
  title: string;
  subtitle: string;
  Icon: (p: { size: number; color: string; strokeWidth: number }) => React.ReactElement;
};

const GOALS: GoalDef[] = [
  {
    value: '5k',
    title: 'Run 5K continuously',
    subtitle: 'No walk breaks — the classic first milestone',
    Icon: (p) => <Zap {...p} />,
  },
  {
    value: 'habit',
    title: 'Build a running habit',
    subtitle: 'Consistency over distance',
    Icon: (p) => <Activity {...p} />,
  },
  {
    value: '10k',
    title: 'Run 10K',
    subtitle: 'Step up the distance',
    Icon: (p) => <Clock {...p} />,
  },
];

const lowerFirst = (text: string) => text.charAt(0).toLowerCase() + text.slice(1);

/**
 * Onboarding · Step 3 — Your goal. Continues to connecting her accounts, never held back by the goal-date warning
 * (a guide only).
 */
export default function OnboardingStep3() {
  const router = useRouter();
  const { onboarding, setOnboarding } = useStore();
  const { goal } = onboarding;
  const estimate = useGoalEstimate(onboarding);
  const [pickingDate, setPickingDate] = useState(false);
  const progression = goal.progression ?? DEFAULT_PROGRESSION;
  // "Keep everything" hides the warning for this goal, pace and date; changing any of them can show it again.
  const warningKey = `${goal.type}|${progression}|${goal.targetDate}`;
  const [keptFor, setKeptFor] = useState<string | null>(null);
  const warning = keptFor === warningKey ? null : estimateWarning(estimate, progression);

  const selectGoal = (type: GoalType) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, type } }));
  const selectProgression = (progression: Progression) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, progression } }));
  const setRunCap = (value: string) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, maxRunMin: runCapFromChoice(value) } }));

  const runDays = goal.runDaysPerWeek ?? 4;
  const strengthDays = goal.strengthDaysPerWeek ?? 0;
  // More run days can squeeze out strength days: keep at least one rest day.
  const setRunDays = (run: number) =>
    setOnboarding((prev) => ({
      ...prev,
      goal: {
        ...prev.goal,
        runDaysPerWeek: run,
        strengthDaysPerWeek: Math.min(prev.goal.strengthDaysPerWeek ?? 0, MAX_TRAINING_DAYS - run),
      },
    }));
  const pickGoalDate = (value: string) => {
    setPickingDate(false);
    setOnboarding((prev) => ({
      ...prev,
      goal: { ...prev.goal, targetDate: value === NO_GOAL_DATE ? undefined : value },
    }));
  };
  const setStrengthDays = (strength: number) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, strengthDaysPerWeek: strength } }));

  return (
    <OnboardingChrome
      step={3}
      title="Your goal"
      subtitle="What are we building toward?"
      ctaLabel="Continue"
      onContinue={() => router.push('/onboarding/accounts')}
    >
      <View style={styles.choices}>
        {GOALS.map((g) => (
          <OptionCard
            key={g.value}
            title={g.title}
            subtitle={g.subtitle}
            Icon={g.Icon}
            selected={goal.type === g.value}
            onPress={() => selectGoal(g.value)}
          />
        ))}
      </View>

      <View style={styles.section}>
        <FieldLabel label="What matters most right now?" />
        <View style={styles.choices}>
          {PROGRESSION_CHOICES.map((p) => (
            <OptionCard
              key={p.value}
              title={p.title}
              subtitle={p.subtitle}
              selected={(goal.progression ?? DEFAULT_PROGRESSION) === p.value}
              onPress={() => selectProgression(p.value)}
            />
          ))}
        </View>
      </View>

      <View style={styles.fields}>
        <ValueField
          label="Target date"
          optional
          value={goal.targetDate ? dayMonth(goal.targetDate) : 'Not set'}
          onPress={() => setPickingDate(true)}
        />
        {warning ? (
          <View style={styles.choices}>
            <Text variant="meta" color="textSecondary">
              {warning.text}
            </Text>
            {warning.moveTo ? (
              <OptionCard
                title="Move the date"
                subtitle={`To ${dayMonth(warning.moveTo)}`}
                selected={false}
                onPress={() => pickGoalDate(warning.moveTo!)}
              />
            ) : null}
            {warning.fasterPace ? (
              <OptionCard
                title="Go faster"
                subtitle={PROGRESSION_CHOICES.find((p) => p.value === warning.fasterPace)!.title}
                selected={false}
                onPress={() => selectProgression(warning.fasterPace!)}
              />
            ) : null}
            {warning.smallerGoal ? (
              <OptionCard
                title="Keep the date"
                subtitle={`Aim to ${lowerFirst(GOALS.find((g) => g.value === warning.smallerGoal)!.title)} instead`}
                selected={false}
                onPress={() => selectGoal(warning.smallerGoal!)}
              />
            ) : null}
            <Pressable hitSlop={8} onPress={() => setKeptFor(warningKey)}>
              <Text variant="meta" weight="500" color="accentCyan">
                Keep everything as it is
              </Text>
            </Pressable>
          </View>
        ) : null}
        <View>
          <FieldLabel label="Run days / week" />
          <SegmentedControl
            options={runDayChoices()}
            value={String(runDays)}
            onChange={(v) => setRunDays(Number(v))}
          />
        </View>
        <View>
          <FieldLabel label="Strength days / week" />
          <SegmentedControl
            options={strengthDayChoices(runDays)}
            value={String(strengthDays)}
            onChange={(v) => setStrengthDays(Number(v))}
          />
        </View>
        <View>
          <FieldLabel label="My runs should never be longer than (min)" optional />
          <SegmentedControl options={RUN_CAP_CHOICES} value={runCapChoice(goal.maxRunMin)} onChange={setRunCap} />
        </View>
      </View>

      <PickListSheet
        visible={pickingDate}
        title="Target date"
        options={goalDateOptions(estimate)}
        selected={goal.targetDate ?? NO_GOAL_DATE}
        onDismiss={() => setPickingDate(false)}
        onPick={pickGoalDate}
      />
    </OnboardingChrome>
  );
}

const styles = StyleSheet.create({
  choices: { gap: 11 },
  section: { marginTop: spacing.xl },
  fields: { gap: 14, marginTop: spacing.xl },
});
