import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, SheetDismiss, SheetHeader, Text } from '@/components';
import { Dumbbell } from '@/components/icons';
import { StrengthGoalChoice } from '@/features/StrengthChoices';
import { strengthGoalTitle, type StrengthGoal } from '@/state/strengthGoal';
import { alpha, colors } from '@/theme';

interface StrengthGoalSheetProps {
  visible: boolean;
  /** Her plan's saved goal. */
  goal: StrengthGoal;
  onDismiss: () => void;
  /** Called after the sheet closes itself. */
  onSave: (goal: StrengthGoal) => void;
}

/**
 * Plan's Strength goal sheet, for a plan with strength days: changes her goal, and adds a weekly leg day where her runs
 * leave room. */
export function StrengthGoalSheet({ visible, goal, onDismiss, onSave }: StrengthGoalSheetProps) {
  const [picked, setPicked] = useState(goal);

  useEffect(() => {
    if (visible) setPicked(goal);
  }, [visible, goal]);

  // Saving the goal she already has just adds the leg days.
  const addsLegDays = picked === goal;

  const save = () => {
    onDismiss();
    onSave(picked);
  };

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<Dumbbell size={26} color={colors.gold} />}
        tileColor={alpha.goldTile}
        title="Strength goal"
        copy="Your upcoming strength workouts will be rewritten for the goal you pick. Your strength days keep their dates and session length. Done workouts and ones already on your Gym Monster stay as they are."
      />
      <Text variant="body" weight="600" style={styles.now}>{`Now: ${strengthGoalTitle(goal)}`}</Text>
      <View style={styles.field}>
        <StrengthGoalChoice goal={picked} onGoal={setPicked} />
      </View>
      <Text variant="body" style={styles.now}>
        A week with no leg day gets a light one in place of an upper body and core day, where your runs leave room.
      </Text>
      <Button
        label={addsLegDays ? 'Add a weekly leg day' : 'Save goal'}
        onPress={save}
        full
      />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  now: { marginBottom: 14 },
  field: { marginBottom: 18 },
});
