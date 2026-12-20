import React, { useState } from 'react';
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
  // Each opening gets a fresh form (even one during the close animation, while `BottomSheet` keeps it mounted).
  const [wasVisible, setWasVisible] = useState(visible);
  const [openings, setOpenings] = useState(0);
  if (visible !== wasVisible) {
    setWasVisible(visible);
    if (visible) setOpenings((n) => n + 1);
  }
  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <HeartRateForm key={openings} current={current} onDismiss={onDismiss} onSave={onSave} />
    </BottomSheet>
  );
}

/**
 * The sheet's contents, mounted afresh on each opening: the boxes start from the latest saved pair then, and a /me
 * re-read while it's open never touches her typing.
 */
function HeartRateForm({ current, onDismiss, onSave }: Omit<HeartRateSheetProps, 'visible'>) {
  const [texts, setTexts] = useState(() => ({
    lthr: current ? String(current.lthrBpm) : '',
    maxHr: current ? String(current.maxHrBpm) : '',
  }));
  const values = heartRateValues(texts.lthr, texts.maxHr);

  return (
    <>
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
    </>
  );
}

const styles = StyleSheet.create({
  fields: { marginBottom: 16 },
  cta: { marginTop: 10, marginBottom: 4 },
});
