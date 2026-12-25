import React, { useState } from 'react';
import { View, StyleSheet } from 'react-native';
import { BottomSheet, Text, Button, SelectRow, SheetDismiss, SheetHeader } from '@/components';
import { ArrowRight } from '@/components/icons';
import { REASONS } from '@/features/workout/workoutView';
import type { useSkip } from '@/features/workout/useSkip';
import { SkipReason } from '@/state/types';
import { colors, alpha } from '@/theme';

interface SkipSheetProps {
  /** The sheet's state and save. While `busy` the button shows a spinner; `error` (why the last save failed) shows
   * above it. */
  skip: ReturnType<typeof useSkip>;
  /** Today's run is already on the watch and stays there, shown under the copy. */
  watchNote?: string | null;
}

/** Skip bottom sheet — reason capture feeds plan adjustment. */
export function SkipSheet({ skip, watchNote = null }: SkipSheetProps) {
  const [reason, setReason] = useState<SkipReason>('too-busy');

  return (
    <BottomSheet visible={skip.open} onDismiss={skip.close}>
      <SheetHeader
        icon={<ArrowRight size={26} color={colors.red} strokeWidth={1.9} />}
        tileColor={alpha.redTile}
        title="Skip this workout?"
        copy="It'll be marked as skipped. Your coach adapts the rest of the week — no need to make it up."
      />
      {watchNote ? (
        <Text variant="bodySmall" color="textSecondary" style={styles.watchNote}>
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

      {skip.error ? (
        <Text variant="bodySmall" color="red" center style={styles.error}>
          {skip.error}
        </Text>
      ) : null}
      <Button label="Skip workout" variant="destructive" loading={skip.busy} onPress={() => skip.confirm(reason)} />
      <SheetDismiss onPress={skip.close} label="Keep it" style={styles.keepIt} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  watchNote: { marginBottom: 22 },
  reasons: { gap: 10, marginBottom: 22 },
  error: { marginBottom: 12 },
  keepIt: { marginTop: 4 },
});
