import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { BottomSheet, Text, Button, SelectRow } from '@/components';
import { ArrowRight } from '@/components/icons';
import { REASONS } from '@/features/workout/workoutView';
import { SkipReason } from '@/state/types';
import { colors, alpha } from '@/theme';

interface SkipSheetProps {
  visible: boolean;
  onDismiss: () => void;
  onConfirm: (reason: SkipReason) => void;
  /** The skip is being saved: the button shows a spinner and can't be tapped again. */
  busy?: boolean;
  /** Why the last save failed, shown above the button. */
  error?: string | null;
  /** Today's run is already on the watch and stays there, shown under the copy. */
  watchNote?: string | null;
}

/** Skip bottom sheet — reason capture feeds plan adjustment. */
export function SkipSheet({ visible, onDismiss, onConfirm, busy = false, error = null, watchNote = null }: SkipSheetProps) {
  const [reason, setReason] = useState<SkipReason>('too-busy');

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <View style={styles.iconTile}>
        <ArrowRight size={26} color={colors.red} strokeWidth={1.9} />
      </View>
      <Text variant="h2" style={styles.title}>
        Skip this workout?
      </Text>
      <Text variant="body" color="textSecondary" style={styles.copy}>
        It'll be marked as skipped. Your coach adapts the rest of the week — no need to make it up.
      </Text>
      {watchNote ? (
        <Text variant="bodySmall" color="textSecondary" style={styles.copy}>
          {watchNote}
        </Text>
      ) : null}

      <View style={styles.reasons}>
        {REASONS.map((r) => (
          <SelectRow
            key={r.value}
            label={r.label}
            selected={reason === r.value}
            onPress={() => setReason(r.value)}
          />
        ))}
      </View>

      {error ? (
        <Text variant="bodySmall" color="red" center style={styles.error}>
          {error}
        </Text>
      ) : null}
      <Button label="Skip workout" variant="destructive" loading={busy} onPress={() => onConfirm(reason)} />
      <Pressable style={styles.keepIt} onPress={onDismiss} hitSlop={6}>
        <Text variant="body" weight="600" color="textSecondary">
          Keep it
        </Text>
      </Pressable>
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  iconTile: {
    width: 52,
    height: 52,
    borderRadius: 14,
    backgroundColor: alpha.redTile,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 16,
  },
  title: { fontSize: 23, marginBottom: 8 },
  copy: { marginBottom: 22 },
  reasons: { gap: 10, marginBottom: 22 },
  error: { marginBottom: 12 },
  keepIt: { alignItems: 'center', paddingVertical: 12, marginTop: 4 },
});
