import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, FieldLabel, SegmentedControl, SheetDismiss, SheetHeader } from '@/components';
import { Dumbbell } from '@/components/icons';
import { sessionMinuteChoices, strengthDayChoices } from '@/state/weeklySplit';
import { alpha, colors } from '@/theme';

interface StrengthSheetProps {
  visible: boolean;
  runDays: number;
  sessionMinutes: number;
  onDismiss: () => void;
  /** Called after the sheet closes itself. */
  onSave: (strengthDays: number, sessionMinutes: number) => void;
}

/** The fewest days the sheet adds, and its first pick: hold back rather than push. */
const MIN_DAYS = 1;

/** Plan's Add strength sheet, for a plan without strength days: days a week and each session's length. */
export function StrengthSheet({ visible, runDays, sessionMinutes, onDismiss, onSave }: StrengthSheetProps) {
  const [days, setDays] = useState(MIN_DAYS);
  const [minutes, setMinutes] = useState(sessionMinutes);

  useEffect(() => {
    if (visible) {
      setDays(MIN_DAYS);
      setMinutes(sessionMinutes);
    }
  }, [visible, sessionMinutes]);

  const save = () => {
    onDismiss();
    onSave(days, minutes);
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
        <FieldLabel label="Session length" />
        <SegmentedControl
          options={sessionMinuteChoices()}
          value={String(minutes)}
          onChange={(v) => setMinutes(Number(v))}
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
