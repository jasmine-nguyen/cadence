import React from 'react';
import { Pressable, ScrollView, StyleSheet } from 'react-native';
import { BottomSheet, Text } from '@/components';
import { Check } from '@/components/icons';
import { displayTime } from '@/state/settings';
import { colors, radius as radii } from '@/theme';

/** 5:00 AM to 9:45 PM in 15-minute steps, as Settings shows them. */
const TIMES = Array.from({ length: (22 - 5) * 4 }, (_, i) =>
  displayTime(`${5 + Math.floor(i / 4)}:${(i % 4) * 15}`),
);

interface ReminderTimeSheetProps {
  visible: boolean;
  /** The time shown now, e.g. '6:00 PM'. */
  selected: string;
  onDismiss: () => void;
  onPick: (time: string) => void;
}

/** Reminder-time bottom sheet: tap a time to save it. */
export function ReminderTimeSheet({ visible, selected, onDismiss, onPick }: ReminderTimeSheetProps) {
  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <Text variant="h2" style={styles.title}>
        Reminder time
      </Text>
      <ScrollView style={styles.list}>
        {TIMES.map((time) => {
          const isSelected = time === selected;
          return (
            <Pressable
              key={time}
              onPress={() => onPick(time)}
              accessibilityRole="button"
              accessibilityState={{ selected: isSelected }}
              style={({ pressed }) => [styles.row, isSelected && styles.rowSelected, pressed && styles.pressed]}
            >
              <Text variant="body" weight={isSelected ? '600' : '500'} color={isSelected ? 'accentCyan' : 'textPrimary'}>
                {time}
              </Text>
              {isSelected && <Check size={18} color={colors.accentCyan} strokeWidth={2.4} />}
            </Pressable>
          );
        })}
      </ScrollView>
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 23, marginBottom: 12 },
  list: { maxHeight: 360 },
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingVertical: 13,
    paddingHorizontal: 14,
    borderRadius: radii.card,
  },
  rowSelected: { backgroundColor: colors.card },
  pressed: { opacity: 0.7 },
});
