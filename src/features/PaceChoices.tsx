import React from 'react';
import { StyleSheet, View } from 'react-native';
import { FieldLabel, OptionCard, SegmentedControl } from '@/components';
import {
  Progression,
  PROGRESSION_CHOICES,
  RUN_CAP_CHOICES,
  runCapChoice,
  runCapFromChoice,
} from '@/state/planProgression';

/** The pace cards ("What matters most right now?"), for onboarding and Plan's pace sheet. */
export function ProgressionCards({ value, onChange }: { value: Progression; onChange: (p: Progression) => void }) {
  return (
    <View style={styles.choices}>
      {PROGRESSION_CHOICES.map((p) => (
        <OptionCard
          key={p.value}
          title={p.title}
          subtitle={p.subtitle}
          selected={value === p.value}
          onPress={() => onChange(p.value)}
        />
      ))}
    </View>
  );
}

/** "My runs should never be longer than (min)": the run-length cap in minutes (null: no limit). */
export function RunCapField({
  value,
  onChange,
}: {
  value: number | null | undefined;
  onChange: (maxRunMin: number | null) => void;
}) {
  return (
    <View>
      <FieldLabel label="My runs should never be longer than (min)" optional />
      <SegmentedControl
        options={RUN_CAP_CHOICES}
        value={runCapChoice(value)}
        onChange={(v) => onChange(runCapFromChoice(v))}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  choices: { gap: 11 },
});
