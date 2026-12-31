import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, SheetDismiss, SheetHeader, Text } from '@/components';
import { Dumbbell } from '@/components/icons';
import { StrengthGoalChoice } from '@/features/StrengthChoices';
import { strengthGoalTitle } from '@/features/plan/strengthDaysView';
import type { StrengthGoal } from '@/state/strengthGoal';
import { alpha, colors } from '@/theme';

interface StrengthGoalSheetProps {
  visible: boolean;
  runDays: number;
  /** Her plan's saved goal. */
  goal: StrengthGoal;
  onDismiss: () => void;
  /** Called after the sheet closes itself. */
  onSave: (goal: StrengthGoal) => void;
}

/** Plan's Strength goal sheet, for a plan with strength days: shows her goal and changes only that. */
export function StrengthGoalSheet({ visible, runDays, goal, onDismiss, onSave }: StrengthGoalSheetProps) {
  const [picked, setPicked] = useState(goal);

  useEffect(() => {
    if (visible) setPicked(goal);
  }, [visible, goal]);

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
        copy="Your upcoming strength workouts will be rewritten for the goal you pick. Your strength days and session length stay the same. Done workouts and ones already on your Gym Monster stay as they are."
      />
      <Text variant="body" weight="600" style={styles.now}>{`Now: ${strengthGoalTitle(goal)}`}</Text>
      <View style={styles.field}>
        <StrengthGoalChoice runDays={runDays} goal={picked} onGoal={setPicked} showLegDayNote={false} />
      </View>
      <Button label="Save goal" onPress={save} disabled={picked === goal} full />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  now: { marginBottom: 14 },
  field: { marginBottom: 18 },
});
