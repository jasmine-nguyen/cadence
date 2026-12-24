import React from 'react';
import { StyleSheet } from 'react-native';
import { BottomSheet, MonthCalendar, SheetDismiss, SheetHeader, Text } from '@/components';
import { CalendarRange } from '@/components/icons';
import { weekOneNote } from '@/features/onboarding/startDay';
import { isoDaysBetween } from '@/state/dates';
import { colors, alpha } from '@/theme';

interface StartDaySheetProps {
  visible: boolean;
  onDismiss: () => void;
  /** From the estimate: the days a start can be picked from (ISO). */
  earliest: string;
  latest: string;
  value: string;
  onPick: (date: string) => void;
}

/** Step 3's start-day sheet: a month calendar of the days the plan can begin on, with which days week 1 has. */
export function StartDaySheet({ visible, onDismiss, earliest, latest, value, onPick }: StartDaySheetProps) {
  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<CalendarRange size={24} color={colors.accentCyan} strokeWidth={2.2} />}
        tileColor={alpha.cyanTile}
        title="When do you want to start?"
        copy="Weeks run Monday to Sunday, so a start later in the week makes week 1 shorter."
      />
      <MonthCalendar choices={isoDaysBetween(earliest, latest)} value={value} onPick={onPick} />
      <Text variant="meta" weight="500" color="textSecondary" center style={styles.note}>
        {weekOneNote(value) ?? 'Week 1 is a full week'}
      </Text>
      <SheetDismiss label="Done" onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  note: { marginTop: 10, marginBottom: 14 },
});
