import React from 'react';
import { Pressable, StyleSheet } from 'react-native';
import { Text } from '@/components';
import { PickListSheet } from '@/features/PickListSheet';
import { periodDayOptions } from '@/features/periodStarts';

interface PeriodStartsSheetProps {
  visible: boolean;
  /** Her today, ISO. */
  today: string;
  /**
   * The start a pick moves: her latest, when it's within the sheet's two weeks (ticked, and can be deleted).
   * Null when there's none or it's older: picking a day then logs a new start and keeps the old one.
   */
  editing: string | null;
  onDismiss: () => void;
  onPick: (date: string) => void;
  onDelete: () => void;
}

/**
 * Pick the day her period started, from the last two weeks. With a start in those two weeks, the pick fixes its date
 * (or she deletes it); otherwise the pick logs a new start.
 */
export function PeriodStartsSheet({ visible, today, editing, onDismiss, onPick, onDelete }: PeriodStartsSheetProps) {
  const options = periodDayOptions(today).map(({ date, label }) => ({ value: date, label }));
  return (
    <PickListSheet
      visible={visible}
      title="When did your period start?"
      options={options}
      selected={editing}
      onDismiss={onDismiss}
      onPick={onPick}
      footer={
        editing && (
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
