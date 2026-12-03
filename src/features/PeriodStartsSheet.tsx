import React from 'react';
import { Pressable, StyleSheet } from 'react-native';
import { Text } from '@/components';
import { PickListSheet } from '@/features/PickListSheet';
import { periodDayOptions } from '@/features/periodStarts';

interface PeriodStartsSheetProps {
  visible: boolean;
  /** Her today, ISO. */
  today: string;
  /** Her latest start's ISO date; null with none logged (picking a day then logs it). */
  latest: string | null;
  onDismiss: () => void;
  onPick: (date: string) => void;
  onDelete: () => void;
}

/** Fix her latest period start: pick the right day from the last two weeks, or delete it. */
export function PeriodStartsSheet({ visible, today, latest, onDismiss, onPick, onDelete }: PeriodStartsSheetProps) {
  const options = periodDayOptions(today).map(({ date, label }) => ({ value: date, label }));
  return (
    <PickListSheet
      visible={visible}
      title="When did your period start?"
      options={options}
      selected={latest}
      onDismiss={onDismiss}
      onPick={onPick}
      footer={
        latest && (
          <Pressable style={styles.delete} onPress={onDelete} accessibilityRole="button" hitSlop={6}>
            <Text variant="body" weight="600" color="red">
              Delete this date
            </Text>
          </Pressable>
        )
      }
    />
  );
}

const styles = StyleSheet.create({
  delete: { alignItems: 'center', paddingTop: 16, paddingBottom: 6 },
});
