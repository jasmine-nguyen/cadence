import React, { useMemo } from 'react';
import { View, StyleSheet } from 'react-native';
import { BottomSheet, Chip, SheetDismiss, SheetHeader, Text } from '@/components';
import { CalendarRange } from '@/components/icons';
import { startDayChoices, weekOneNote } from '@/features/onboarding/startDay';
import { weekdayDayMonth } from '@/state/dates';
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

/** Step 3's start-day sheet: each day the plan can begin on, with which days a short week 1 has. */
export function StartDaySheet({ visible, onDismiss, earliest, latest, value, onPick }: StartDaySheetProps) {
  const note = weekOneNote(value);
  const days = useMemo(() => startDayChoices(earliest, latest), [earliest, latest]);
  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<CalendarRange size={24} color={colors.accentCyan} strokeWidth={2.2} />}
        tileColor={alpha.cyanTile}
        title="When do you want to start?"
        copy="Weeks run Monday to Sunday, so a start later in the week makes week 1 shorter."
      />
      <View style={styles.chips}>
        {days.map((date) => (
          <Chip key={date} label={weekdayDayMonth(date)} selected={value === date} onPress={() => onPick(date)} />
        ))}
      </View>
      {note ? (
        <Text variant="meta" weight="500" color="textSecondary" style={styles.note}>
          {note}
        </Text>
      ) : null}
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 14 },
  note: { marginBottom: 22 },
});
