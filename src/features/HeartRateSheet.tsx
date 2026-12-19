import React, { useEffect, useRef, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, SheetDismiss, SheetHeader } from '@/components';
import { Activity } from '@/components/icons';
import { HeartRateFields } from '@/features/HeartRateFields';
import { HeartRatePair, heartRateNote, heartRateValues } from '@/state/heartRate';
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
  const [texts, setTexts] = useState({ lthr: '', maxHr: '' });
  // Each opening starts from the latest saved pair; a /me re-read while open never touches her typing.
  const latest = useRef(current);
  latest.current = current;
  const wasVisible = useRef(false);
  useEffect(() => {
    if (visible && !wasVisible.current) {
      const saved = latest.current;
      setTexts({ lthr: saved ? String(saved.lthrBpm) : '', maxHr: saved ? String(saved.maxHrBpm) : '' });
    }
    wasVisible.current = visible;
  }, [visible]);

  const values = heartRateValues(texts.lthr, texts.maxHr);

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<Activity size={24} color={colors.red} strokeWidth={1.8} />}
        tileColor={alpha.redTile}
        title="Heart rate"
        copy={`${heartRateNote(current !== null)} New values apply to runs Cadence writes from now on.`}
      />

      <View style={styles.fields}>
        <HeartRateFields
          lthr={texts.lthr}
          maxHr={texts.maxHr}
          onChange={(lthr, maxHr) => setTexts({ lthr, maxHr })}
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
