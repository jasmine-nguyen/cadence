import React, { useState } from 'react';
import { View, StyleSheet, StyleProp, ViewStyle } from 'react-native';
import { useRouter } from 'expo-router';
import { TextField, SegmentedControl, FieldLabel, Text } from '@/components';
import { HeartRateFields } from '@/features/HeartRateFields';
import { OnboardingChrome } from '@/features/onboarding/OnboardingChrome';
import { AGE_RANGE, PROFILE_NUMBER_MAX, profileNumber } from '@/features/onboarding/planGeneration';
import { heartRateValues } from '@/state/heartRate';
import { useStore } from '@/state/store';
import { Sex } from '@/state/types';
import { spacing } from '@/theme';

const SEX_OPTIONS: { value: Sex; label: string }[] = [
  { value: 'female', label: 'Female' },
  { value: 'male', label: 'Male' },
  { value: 'na', label: 'Rather not' },
];

type NumberKey = 'age' | 'weight' | 'height';

/**
 * An editable number box. Keeps her typed text (e.g. "64.") while saving the parsed number;
 * text the server would refuse is left out, with a hint under the box.
 */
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
  const refused = text.trim() !== '' && profileNumber(field, text) === undefined;
  const hint =
    field === 'age' ? `Enter an age from ${AGE_RANGE.min} to ${AGE_RANGE.max}` : `Enter a number up to ${PROFILE_NUMBER_MAX}`;
  return (
    <TextField
      style={style}
      label={label}
      optional
      value={text}
      placeholder={unit}
      error={refused ? hint : undefined}
      keyboardType={decimal ? 'decimal-pad' : 'number-pad'}
      onChangeText={(t) => {
        setText(t);
        const value = profileNumber(field, t);
        setOnboarding((prev) => ({ ...prev, profile: { ...prev.profile, [field]: value } }));
      }}
    />
  );
}

/**
 * Her threshold and max heart rate. Keeps both typed texts; the profile holds the pair only while it's valid, so a
 * blank or half-typed pair is left out of the build (her saved values stay).
 */
function HeartRateBoxes() {
  const { onboarding, setOnboarding } = useStore();
  const [texts, setTexts] = useState(() => ({
    lthr: String(onboarding.profile.lthr ?? ''),
    maxHr: String(onboarding.profile.maxHr ?? ''),
  }));
  return (
    <View>
      <HeartRateFields
        lthr={texts.lthr}
        maxHr={texts.maxHr}
        onChange={(lthr, maxHr) => {
          setTexts({ lthr, maxHr });
          const pair = heartRateValues(lthr, maxHr);
          setOnboarding((prev) => ({
            ...prev,
            profile: { ...prev.profile, lthr: pair?.lthrBpm, maxHr: pair?.maxHrBpm },
          }));
        }}
      />
      <Text variant="meta" color="textMuted" style={styles.note}>
        From your watch's heart-rate zones. Leave both empty to train by feel.
      </Text>
    </View>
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

        <HeartRateBoxes />
      </View>
    </OnboardingChrome>
  );
}

const styles = StyleSheet.create({
  fields: { gap: spacing.lg },
  twoUp: { flexDirection: 'row', gap: 14 },
  half: { flex: 1 },
  note: { marginTop: 8 },
});
