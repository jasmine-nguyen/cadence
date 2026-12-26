import React from 'react';
import { View } from 'react-native';
import { FieldLabel, OptionCards, SegmentedControl } from '@/components';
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
    <OptionCards options={PROGRESSION_CHOICES} value={value} onChange={onChange} />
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
