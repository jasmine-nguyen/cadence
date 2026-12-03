import React from 'react';
import { Pressable, ScrollView, StyleSheet } from 'react-native';
import { BottomSheet, Text } from '@/components';
import { Check } from '@/components/icons';
import { colors, radius as radii } from '@/theme';

interface PickListSheetProps {
  visible: boolean;
  title: string;
  options: { value: string; label: string }[];
  /** The option's value shown now; null when none is picked yet. */
  selected: string | null;
  onDismiss: () => void;
  onPick: (value: string) => void;
  /** Shown under the list, e.g. a delete button. */
  footer?: React.ReactNode;
}

/** A bottom sheet listing options (the selected one ticked): tap one to pick it. */
export function PickListSheet({ visible, title, options, selected, onDismiss, onPick, footer }: PickListSheetProps) {
  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <Text variant="h2" style={styles.title}>
        {title}
      </Text>
      <ScrollView style={styles.list}>
        {options.map(({ value, label }) => {
          const isSelected = value === selected;
          return (
            <Pressable
              key={value}
              onPress={() => onPick(value)}
              accessibilityRole="button"
              accessibilityState={{ selected: isSelected }}
              style={({ pressed }) => [styles.row, isSelected && styles.rowSelected, pressed && styles.pressed]}
            >
              <Text variant="body" weight={isSelected ? '600' : '500'} color={isSelected ? 'accentCyan' : 'textPrimary'}>
                {label}
              </Text>
              {isSelected && <Check size={18} color={colors.accentCyan} strokeWidth={2.4} />}
            </Pressable>
          );
        })}
      </ScrollView>
      {footer}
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
