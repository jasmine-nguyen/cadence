import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, SheetDismiss, SheetHeader } from '@/components';
import { Activity } from '@/components/icons';
import { HeartRateFields } from '@/features/HeartRateFields';
import { HeartRatePair, heartRateValues } from '@/state/heartRate';
import { alpha, colors } from '@/theme';

interface HeartRateSheetProps {
  visible: boolean;
  /** Her saved pair, or null (effort targets). */
  current: HeartRatePair | null;
  onDismiss: () => void;
  /** A valid pair, or both null to go back to effort targets. */
  onSave: (pair: { lthrBpm: number | null; maxHrBpm: number | null }) => void;
}

/** Her threshold and max heart rate: both, or both empty to train by feel. */
export function HeartRateSheet({ visible, current, onDismiss, onSave }: HeartRateSheetProps) {
  const [lthr, setLthr] = useState('');
  const [maxHr, setMaxHr] = useState('');
  const savedLthr = current ? String(current.lthrBpm) : '';
  const savedMax = current ? String(current.maxHrBpm) : '';
  // Each opening starts from what's saved.
  useEffect(() => {
    if (!visible) return;
    setLthr(savedLthr);
    setMaxHr(savedMax);
  }, [visible, savedLthr, savedMax]);

  const values = heartRateValues(lthr, maxHr);

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<Activity size={24} color={colors.red} strokeWidth={1.8} />}
        tileColor={alpha.redTile}
        title="Heart rate"
        copy="From your watch's heart-rate zones. Leave both empty to train by feel. New values apply to runs Cadence writes from now on."
      />

      <View style={styles.fields}>
        <HeartRateFields
          lthr={lthr}
          maxHr={maxHr}
          onChange={(l, m) => {
            setLthr(l);
            setMaxHr(m);
          }}
        />
      </View>

      <Button
        label="Save"
        onPress={() => values !== undefined && onSave(values ?? { lthrBpm: null, maxHrBpm: null })}
        disabled={values === undefined}
        style={styles.cta}
      />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  fields: { marginBottom: 16 },
  cta: { marginTop: 10, marginBottom: 4 },
});
