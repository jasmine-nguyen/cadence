import React, { useState } from 'react';
import { Pressable, View, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import { Chip, ValueField, FieldLabel, OptionCard, SegmentedControl, Text } from '@/components';
import { Zap, Activity, Clock } from '@/components/icons';
import type { GoalDateOptionKind } from '@/features/onboarding/goalDate';
import { GoalDateSheet } from '@/features/onboarding/GoalDateSheet';
import { OnboardingChrome } from '@/features/onboarding/OnboardingChrome';
import { StartDaySheet } from '@/features/onboarding/StartDaySheet';
import { effectiveStartDay, weekOneNote } from '@/features/onboarding/startDay';
import { useGoalDateEstimate } from '@/features/onboarding/useGoalDateEstimate';
import { dayMonth, weekdayDayMonth } from '@/state/dates';
import { useStore } from '@/state/store';
import { GoalType } from '@/state/types';
import { ProgressionCards, RunCapField } from '@/features/PaceChoices';
import { DEFAULT_PROGRESSION, Progression } from '@/state/planProgression';
import {
  DEFAULT_STRENGTH_SESSION_MINUTES,
  MAX_TRAINING_DAYS,
  runDayChoices,
  sessionMinuteChoices,
  strengthDayChoices,
} from '@/state/weeklySplit';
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

/** Onboarding · Step 3 — Your goal. Continues to connecting her accounts. */
export default function OnboardingStep3() {
  const router = useRouter();
  const { onboarding, setOnboarding } = useStore();
  const { goal } = onboarding;

  const selectGoal = (type: GoalType) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, type } }));
  const selectProgression = (progression: Progression) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, progression } }));
  const setTargetDate = (targetDate: string | undefined) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, targetDate } }));
  const goalDate = useGoalDateEstimate();
  const [dateSheet, setDateSheet] = useState(false);
  const setStartDate = (startDate: string) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, startDate } }));
  // The day the build sends: her pick while the server offers it, else the earliest.
  const startDay = goalDate.reply ? effectiveStartDay(goal.startDate, goalDate.reply) : undefined;
  const [startSheet, setStartSheet] = useState(false);
  const chooseOption = (kind: GoalDateOptionKind) => {
    const reply = goalDate.reply;
    if (kind === 'move' && reply?.readyBy) setTargetDate(reply.readyBy);
    else if (kind === 'faster' && reply?.faster) selectProgression(reply.faster.progression);
    else goalDate.keep();
  };
  const setRunCap = (maxRunMin: number | null) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, maxRunMin } }));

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
  const setStrengthDays = (strength: number) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, strengthDaysPerWeek: strength } }));
  const setSessionMinutes = (minutes: number) =>
    setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, strengthSessionMinutes: minutes } }));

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
        <ProgressionCards value={goal.progression ?? DEFAULT_PROGRESSION} onChange={selectProgression} />
      </View>

      <View style={styles.fields}>
        <ValueField
          label="Start"
          value={startDay ? weekdayDayMonth(startDay) : 'Loading…'}
          suffix={startDay ? weekOneNote(startDay) ?? undefined : undefined}
          onPress={goalDate.reply ? () => setStartSheet(true) : goalDate.reload}
        />
        <View>
          <ValueField
            label="Target date"
            optional
            value={goal.targetDate ? dayMonth(goal.targetDate) : 'Not set'}
            onPress={goalDate.reply ? () => setDateSheet(true) : goalDate.reload}
          />
          {!goalDate.reply && goalDate.error ? (
            <Pressable accessibilityRole="button" onPress={goalDate.reload}>
              <Text variant="meta" weight="500" color="textSecondary" style={styles.note}>
                Couldn't load the dates. Tap to try again.
              </Text>
            </Pressable>
          ) : null}
          {goalDate.note ? (
            <View style={styles.note}>
              <Text variant="meta" weight="500" color="textSecondary">
                {goalDate.note.message}
              </Text>
              <View style={styles.dateChoices}>
                {goalDate.note.options.map((option) => (
                  <Chip key={option.kind} label={option.label} onPress={() => chooseOption(option.kind)} />
                ))}
              </View>
            </View>
          ) : null}
        </View>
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
          <Text variant="meta" weight="500" color="textMuted" style={styles.note}>
            Strength days need a Speediance Gym Monster.
          </Text>
        </View>
        {strengthDays > 0 && (
          <View>
            <FieldLabel label="Strength session length" />
            <SegmentedControl
              options={sessionMinuteChoices()}
              value={String(goal.strengthSessionMinutes ?? DEFAULT_STRENGTH_SESSION_MINUTES)}
              onChange={(v) => setSessionMinutes(Number(v))}
            />
          </View>
        )}
        <RunCapField value={goal.maxRunMin} onChange={setRunCap} />
      </View>
      {goalDate.reply && startDay ? (
        <StartDaySheet
          visible={startSheet}
          onDismiss={() => setStartSheet(false)}
          earliest={goalDate.reply.earliestStartDate}
          latest={goalDate.reply.latestStartDate}
          value={startDay}
          onPick={setStartDate}
        />
      ) : null}
      {goalDate.reply ? (
        <GoalDateSheet
          visible={dateSheet}
          onDismiss={() => setDateSheet(false)}
          startDate={goalDate.reply.startDate}
          latestTargetDate={goalDate.reply.latestTargetDate}
          value={goal.targetDate}
          onPick={setTargetDate}
        />
      ) : null}
    </OnboardingChrome>
  );
}

const styles = StyleSheet.create({
  choices: { gap: 11 },
  section: { marginTop: spacing.xl },
  fields: { gap: 14, marginTop: spacing.xl },
  note: { marginTop: 8 },
  dateChoices: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginTop: 8 },
});
