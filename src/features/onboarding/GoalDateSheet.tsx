import React from 'react';
import { View, StyleSheet } from 'react-native';
import { BottomSheet, Chip, SheetDismiss, SheetHeader } from '@/components';
import { CalendarRange } from '@/components/icons';
import { sundayChoices } from '@/features/onboarding/goalDate';
import { dayMonth } from '@/state/dates';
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

/** Step 3's goal-date sheet: each Sunday the plan can end on (a plan week ends on Sunday), or no date. */
export function GoalDateSheet({ visible, onDismiss, startDate, latestTargetDate, value, onPick }: GoalDateSheetProps) {
  const pick = (date: string | undefined) => {
    onPick(date);
    onDismiss();
  };
  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<CalendarRange size={24} color={colors.accentCyan} strokeWidth={2.2} />}
        tileColor={alpha.cyanTile}
        title="Goal date"
        copy="The Sunday you'd like to be ready by. With no date, the plan runs the goal's usual length."
      />
      <View style={styles.chips}>
        <Chip label="No date" selected={!value} onPress={() => pick(undefined)} />
        {sundayChoices(startDate, latestTargetDate).map((date) => (
          <Chip key={date} label={dayMonth(date)} selected={value === date} onPress={() => pick(date)} />
        ))}
      </View>
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 22 },
});
