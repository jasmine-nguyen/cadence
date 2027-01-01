import React from 'react';
import { StyleSheet, View } from 'react-native';
import { FieldLabel, OptionCards, SegmentedControl, Text } from '@/components';
import { StrengthGoal, STRENGTH_GOAL_CHOICES } from '@/state/strengthGoal';
import { MAX_RUN_DAYS_WITH_LEGS, noRoomForLegDay, sessionMinuteChoices } from '@/state/weeklySplit';

interface StrengthChoicesProps {
  runDays: number;
  goal: StrengthGoal;
  onGoal: (goal: StrengthGoal) => void;
  sessionMinutes: number;
  onSessionMinutes: (minutes: number) => void;
}

interface StrengthGoalChoiceProps {
  goal: StrengthGoal;
  onGoal: (goal: StrengthGoal) => void;
}

/** Her strength goal's cards: onboarding, Add strength and Plan's Strength goal sheet. */
export function StrengthGoalChoice({ goal, onGoal }: StrengthGoalChoiceProps) {
  return (
    <>
      <FieldLabel label="What do you want from strength?" />
      <OptionCards options={STRENGTH_GOAL_CHOICES} value={goal} onChange={onGoal} />
    </>
  );
}

/** Her strength goal and session length, for onboarding's strength step and Plan's Add strength sheet. */
export function StrengthChoices({ runDays, goal, onGoal, sessionMinutes, onSessionMinutes }: StrengthChoicesProps) {
  return (
    <View style={styles.fields}>
      <View>
        <StrengthGoalChoice goal={goal} onGoal={onGoal} />
        {noRoomForLegDay(runDays) ? (
          <Text variant="meta" weight="500" color="textSecondary" style={styles.note}>
            {`With ${runDays} run days there's rarely room for a leg day, as legs rest the day before and after a run. Strength will be mostly upper body and core. For leg days, choose ${MAX_RUN_DAYS_WITH_LEGS} run days or fewer.`}
          </Text>
        ) : null}
      </View>
      <View>
        <FieldLabel label="Session length" />
        <SegmentedControl
          options={sessionMinuteChoices()}
          value={String(sessionMinutes)}
          onChange={(v) => onSessionMinutes(Number(v))}
        />
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  fields: { gap: 18 },
  note: { marginTop: 10 },
});
