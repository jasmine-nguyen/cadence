import React, { useState } from 'react';
import { View, StyleSheet, StyleProp, ViewStyle } from 'react-native';
import { useRouter } from 'expo-router';
import { TextField, SegmentedControl, FieldLabel } from '@/components';
import { OnboardingChrome } from '@/features/onboarding/OnboardingChrome';
import { useStore } from '@/state/store';
import { Sex } from '@/state/types';
import { spacing } from '@/theme';

const SEX_OPTIONS: { value: Sex; label: string }[] = [
  { value: 'female', label: 'Female' },
  { value: 'male', label: 'Male' },
  { value: 'na', label: 'Rather not' },
];

type NumberKey = 'age' | 'weight' | 'height';

/** A positive number, or undefined for a blank or unreadable box (left out of the request). */
function parseNumber(text: string): number | undefined {
  const n = Number(text.trim().replace(',', '.'));
  return text.trim() && Number.isFinite(n) && n > 0 ? n : undefined;
}

/** An editable number box. Keeps her typed text (e.g. "64.") while saving the parsed number. */
function NumberField({
  label,
  unit,
  field,
  decimal = false,
  style,
}: {
  label: string;
  unit: string;
  field: NumberKey;
  decimal?: boolean;
  style?: StyleProp<ViewStyle>;
}) {
  const { onboarding, setOnboarding } = useStore();
  const [text, setText] = useState(() => String(onboarding.profile[field] ?? ''));
  return (
    <TextField
      style={style}
      label={label}
      optional
      value={text}
      placeholder={unit}
      keyboardType={decimal ? 'decimal-pad' : 'number-pad'}
      onChangeText={(t) => {
        setText(t);
        const n = parseNumber(t);
        // The server takes whole years only.
        const value = n === undefined || decimal ? n : Math.round(n);
        setOnboarding((prev) => ({ ...prev, profile: { ...prev.profile, [field]: value } }));
      }}
    />
  );
}

/** Onboarding · Step 1 — About you. All fields optional. */
export default function OnboardingStep1() {
  const router = useRouter();
  const { onboarding, setOnboarding } = useStore();
  const { profile } = onboarding;

  return (
    <OnboardingChrome
      step={1}
      title="About you"
      subtitle="This helps tune your paces. Everything here is optional."
      ctaLabel="Continue"
      onContinue={() => router.push('/onboarding/step2')}
    >
      <View style={styles.fields}>
        <NumberField label="Age" unit="years" field="age" />

        <View style={styles.twoUp}>
          <NumberField style={styles.half} label="Weight" unit="kg" field="weight" decimal />
          <NumberField style={styles.half} label="Height" unit="cm" field="height" decimal />
        </View>

        <View>
          <FieldLabel label="Sex" optional />
          <SegmentedControl
            options={SEX_OPTIONS}
            value={profile.sex ?? null}
            onChange={(sex) =>
              setOnboarding((prev) => ({ ...prev, profile: { ...prev.profile, sex } }))
            }
          />
        </View>
      </View>
    </OnboardingChrome>
  );
}

const styles = StyleSheet.create({
  fields: { gap: spacing.lg },
  twoUp: { flexDirection: 'row', gap: 14 },
  half: { flex: 1 },
});
