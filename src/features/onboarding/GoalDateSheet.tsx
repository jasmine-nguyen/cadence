import React from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Chip, MonthCalendar, SheetDismiss, SheetHeader } from '@/components';
import { CalendarRange } from '@/components/icons';
import { sundayChoices } from '@/features/onboarding/goalDate';
import { colors, alpha } from '@/theme';

interface GoalDateSheetProps {
  visible: boolean;
  onDismiss: () => void;
  /** From the estimate: the plan's first Monday and the latest goal date the server takes (ISO). */
  startDate: string;
  latestTargetDate: string;
  value: string | undefined;
  /** A Sunday (ISO), or undefined for no date. */
  onPick: (date: string | undefined) => void;
}

/** Step 3's goal-date sheet: a month calendar of the Sundays the plan can end on (a plan week ends on Sunday), or no date. */
export function GoalDateSheet({ visible, onDismiss, startDate, latestTargetDate, value, onPick }: GoalDateSheetProps) {
  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<CalendarRange size={24} color={colors.accentCyan} strokeWidth={2.2} />}
        tileColor={alpha.cyanTile}
        title="Goal date"
        copy="The Sunday you'd like to be ready by. With no date, the plan runs the goal's usual length."
      />
      <MonthCalendar choices={sundayChoices(startDate, latestTargetDate)} value={value} onPick={onPick} />
      {/* One row, so Done shows without scrolling on the Duo's short outer screen. */}
      <View style={styles.actions}>
        <Chip label="No date" selected={!value} onPress={() => onPick(undefined)} />
        <SheetDismiss label="Done" onPress={onDismiss} style={styles.done} />
      </View>
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  actions: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginTop: 8 },
  done: { paddingHorizontal: 15 },
});
