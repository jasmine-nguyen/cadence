import React, { useEffect, useState } from 'react';
import { StyleSheet, View } from 'react-native';
import { BottomSheet, Button, FieldLabel, OptionCard, SegmentedControl, Text } from '@/components';
import {
  Progression,
  PROGRESSION_CHOICES,
  RUN_CAP_CHOICES,
  runCapChoice,
  runCapFromChoice,
} from '@/state/planProgression';
import { spacing } from '@/theme';

interface PlanPaceSheetProps {
  visible: boolean;
  /** The plan's pace and cap now (null: no cap): picked when the sheet opens. */
  progression: Progression;
  maxRunMin: number | null;
  onDismiss: () => void;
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

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <Text variant="h2" style={styles.title}>
        Your plan&apos;s pace
      </Text>
      <Text variant="bodySmall" color="textSecondary">
        From next Monday; this week stays as it is.
      </Text>
      <View style={styles.choices}>
        {PROGRESSION_CHOICES.map((p) => (
          <OptionCard
            key={p.value}
            title={p.title}
            subtitle={p.subtitle}
            selected={picked === p.value}
            onPress={() => setPicked(p.value)}
          />
        ))}
      </View>
      <View style={styles.cap}>
        <FieldLabel label="My runs should never be longer than (min)" optional />
        <SegmentedControl
          options={RUN_CAP_CHOICES}
          value={runCapChoice(cap)}
          onChange={(v) => setCap(runCapFromChoice(v))}
        />
      </View>
      <Button label="Change pace" disabled={!changed} onPress={() => onSave(picked, cap)} style={styles.save} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  title: { fontSize: 23, marginBottom: 6 },
  choices: { gap: 11, marginTop: spacing.lg },
  cap: { marginTop: spacing.lg },
  save: { marginTop: spacing.xl },
});
