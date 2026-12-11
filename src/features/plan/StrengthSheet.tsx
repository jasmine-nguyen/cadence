import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, FieldLabel, SegmentedControl, SheetDismiss, SheetHeader } from '@/components';
import { Dumbbell } from '@/components/icons';
import { sessionMinuteChoices, strengthDayChoices } from '@/state/weeklySplit';
import { alpha, colors } from '@/theme';

interface StrengthSheetProps {
  visible: boolean;
  runDays: number;
  strengthDays: number;
  sessionMinutes: number;
  onDismiss: () => void;
  /** Called only when she changed something. */
  onSave: (strengthDays: number, sessionMinutes: number) => void;
}

/** Plan's Strength sheet: strength days a week and each session's length, saved together. */
export function StrengthSheet({ visible, runDays, strengthDays, sessionMinutes, onDismiss, onSave }: StrengthSheetProps) {
  const [days, setDays] = useState(strengthDays);
  const [minutes, setMinutes] = useState(sessionMinutes);

  useEffect(() => {
    if (visible) {
      setDays(strengthDays);
      setMinutes(sessionMinutes);
    }
  }, [visible, strengthDays, sessionMinutes]);

  const save = () => {
    onDismiss();
    if (days !== strengthDays || minutes !== sessionMinutes) onSave(days, minutes);
  };

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<Dumbbell size={26} color={colors.gold} />}
        tileColor={alpha.goldTile}
        title="Strength"
        copy="Days you've already done stay as they are."
      />
      <View style={styles.field}>
        <FieldLabel label="Strength days / week" />
        <SegmentedControl options={strengthDayChoices(runDays)} value={String(days)} onChange={(v) => setDays(Number(v))} />
      </View>
      <View style={styles.field}>
        <FieldLabel label="Session length" />
        <SegmentedControl
          options={sessionMinuteChoices()}
          value={String(minutes)}
          onChange={(v) => setMinutes(Number(v))}
        />
      </View>
      <Button label="Save" onPress={save} full />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  field: { marginBottom: 18 },
});
