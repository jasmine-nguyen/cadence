import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, SheetDismiss, SheetHeader, Text } from '@/components';
import { Activity } from '@/components/icons';
import { ProgressionCards, RunCapField } from '@/features/PaceChoices';
import { usePaceEstimate } from '@/features/plan/usePaceEstimate';
import { Progression } from '@/state/planProgression';
import { alpha, colors, spacing } from '@/theme';

interface PlanPaceSheetProps {
  visible: boolean;
  /** The plan's pace and cap now (null: no cap): picked when the sheet opens. */
  progression: Progression;
  maxRunMin: number | null;
  onDismiss: () => void;
  /** "Ease next week only": asks first over the open sheet, so Cancel comes back to it. */
  onHoldWeek: () => void;
  /** Called after the sheet closes itself, only when she changed something. */
  onSave: (progression: Progression, maxRunMin: number | null) => void;
}

/**
 * Plan's Intensity sheet: easing just next week (the hold week), or the whole plan's pace from there: onboarding's pace cards and run-length cap, and on a plan with a goal date whether the picked
 * pace still makes it (`usePaceEstimate`); Save is off until something changed.
 */
export function PlanPaceSheet({ visible, progression, maxRunMin, onDismiss, onHoldWeek, onSave }: PlanPaceSheetProps) {
  const [picked, setPicked] = useState(progression);
  const [cap, setCap] = useState(maxRunMin);
  useEffect(() => {
    if (!visible) return;
    setPicked(progression);
    setCap(maxRunMin);
  }, [visible, progression, maxRunMin]);
  const goalDateLine = usePaceEstimate(visible, picked);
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
        title="Your plan's intensity"
        copy="From next Monday; this week stays as it is."
      />
      <Text variant="overline" color="textMuted" style={styles.label}>
        Too much right now?
      </Text>
      <Button label="Ease next week only" variant="outline" onPress={onHoldWeek} />
      <Text variant="overline" color="textMuted" style={[styles.section, styles.label]}>
        The rest of your plan
      </Text>
      <View>
        <ProgressionCards value={picked} onChange={setPicked} />
      </View>
      <View style={styles.section}>
        <RunCapField value={cap} onChange={setCap} />
      </View>
      {goalDateLine ? (
        <Text variant="meta" weight="500" color="textSecondary" style={styles.section}>
          {goalDateLine}
        </Text>
      ) : null}
      <Button label="Change intensity" disabled={!changed} onPress={save} style={styles.save} />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  section: { marginTop: spacing.lg },
  label: { marginBottom: spacing.sm },
  save: { marginTop: spacing.xl },
});
