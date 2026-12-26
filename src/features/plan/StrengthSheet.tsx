import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, FieldLabel, SegmentedControl, SheetDismiss, SheetHeader } from '@/components';
import { Dumbbell } from '@/components/icons';
import { StrengthChoices } from '@/features/StrengthChoices';
import type { StrengthGoal } from '@/state/strengthGoal';
import { strengthDayChoices } from '@/state/weeklySplit';
import { alpha, colors } from '@/theme';

interface StrengthSheetProps {
  visible: boolean;
  runDays: number;
  sessionMinutes: number;
  goal: StrengthGoal;
  onDismiss: () => void;
  /** Called after the sheet closes itself. */
  onSave: (strengthDays: number, sessionMinutes: number, goal: StrengthGoal) => void;
}

/** The fewest days the sheet adds, and its first pick: hold back rather than push. */
const MIN_DAYS = 1;

/** Plan's Add strength sheet, for a plan without strength days: days a week, her strength goal and each session's length. */
export function StrengthSheet({ visible, runDays, sessionMinutes, goal, onDismiss, onSave }: StrengthSheetProps) {
  const [days, setDays] = useState(MIN_DAYS);
  const [minutes, setMinutes] = useState(sessionMinutes);
  const [strengthGoal, setStrengthGoal] = useState(goal);

  useEffect(() => {
    if (visible) {
      setDays(MIN_DAYS);
      setMinutes(sessionMinutes);
      setStrengthGoal(goal);
    }
  }, [visible, sessionMinutes, goal]);

  const save = () => {
    onDismiss();
    onSave(days, minutes, strengthGoal);
  };

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<Dumbbell size={26} color={colors.gold} />}
        tileColor={alpha.goldTile}
        title="Add strength"
        copy="They go on days without a run. Your runs stay where they are."
      />
      <View style={styles.field}>
        <FieldLabel label="Strength days a week" />
        <SegmentedControl
          options={strengthDayChoices(runDays, MIN_DAYS)}
          value={String(days)}
          onChange={(v) => setDays(Number(v))}
        />
      </View>
      <View style={styles.field}>
        <StrengthChoices
          runDays={runDays}
          goal={strengthGoal}
          onGoal={setStrengthGoal}
          sessionMinutes={minutes}
          onSessionMinutes={setMinutes}
        />
      </View>
      <Button label="Add strength" onPress={save} full />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  field: { marginBottom: 18 },
});
