import React from 'react';
import { StyleSheet, View } from 'react-native';
import { FieldLabel, OptionCard, SegmentedControl, Text } from '@/components';
import { StrengthGoal, STRENGTH_GOAL_CHOICES } from '@/state/strengthGoal';
import { noRoomForLegDay, sessionMinuteChoices } from '@/state/weeklySplit';

interface StrengthChoicesProps {
  runDays: number;
  goal: StrengthGoal;
  onGoal: (goal: StrengthGoal) => void;
  sessionMinutes: number;
  onSessionMinutes: (minutes: number) => void;
}

/** Her strength goal and session length, for onboarding's strength step and Plan's Add strength sheet. */
export function StrengthChoices({ runDays, goal, onGoal, sessionMinutes, onSessionMinutes }: StrengthChoicesProps) {
  return (
    <View style={styles.fields}>
      <View>
        <FieldLabel label="What do you want from strength?" />
        <View style={styles.choices}>
          {STRENGTH_GOAL_CHOICES.map((choice) => (
            <OptionCard
              key={choice.value}
              title={choice.title}
              subtitle={choice.subtitle}
              selected={goal === choice.value}
              onPress={() => onGoal(choice.value)}
            />
          ))}
        </View>
        {noRoomForLegDay(runDays) ? (
          <Text variant="meta" weight="500" color="textSecondary" style={styles.note}>
            {`With ${runDays} run days there's rarely room for a leg day, as legs rest the day before and after a run. Strength will be mostly upper body and core. For leg days, choose 3 run days or fewer.`}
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
  choices: { gap: 11 },
  note: { marginTop: 10 },
});
