import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, SheetDismiss, SheetHeader } from '@/components';
import { Activity } from '@/components/icons';
import { ProgressionCards, RunCapField } from '@/features/PaceChoices';
import { Progression } from '@/state/planProgression';
import { alpha, colors, spacing } from '@/theme';

interface PlanPaceSheetProps {
  visible: boolean;
  /** The plan's pace and cap now (null: no cap): picked when the sheet opens. */
  progression: Progression;
  maxRunMin: number | null;
  onDismiss: () => void;
  /** Called after the sheet closes itself, only when she changed something. */
  onSave: (progression: Progression, maxRunMin: number | null) => void;
}

/** Plan's pace sheet: onboarding's pace cards and run-length cap; Save is off until something changed. */
export function PlanPaceSheet({ visible, progression, maxRunMin, onDismiss, onSave }: PlanPaceSheetProps) {
  const [picked, setPicked] = useState(progression);
  const [cap, setCap] = useState(maxRunMin);
  useEffect(() => {
    if (!visible) return;
    setPicked(progression);
    setCap(maxRunMin);
  }, [visible, progression, maxRunMin]);
  const changed = picked !== progression || cap !== maxRunMin;
  const save = () => {
    onDismiss();
    onSave(picked, cap);
  };

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<Activity size={26} color={colors.accentCyan} />}
        tileColor={alpha.cyanTile}
        title="Your plan's pace"
        copy="From next Monday; this week stays as it is."
      />
      <View style={styles.section}>
        <ProgressionCards value={picked} onChange={setPicked} />
      </View>
      <View style={styles.section}>
        <RunCapField value={cap} onChange={setCap} />
      </View>
      <Button label="Change pace" disabled={!changed} onPress={save} style={styles.save} />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  section: { marginTop: spacing.lg },
  save: { marginTop: spacing.xl },
});
