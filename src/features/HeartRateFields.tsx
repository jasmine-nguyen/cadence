import React from 'react';
import { StyleSheet, View } from 'react-native';
import { FieldError, TextField } from '@/components';
import { heartRateProblem } from '@/state/heartRate';

interface HeartRateFieldsProps {
  lthr: string;
  maxHr: string;
  onChange: (lthr: string, maxHr: string) => void;
}

/** Her threshold and max heart rate side by side, with one hint under the pair (`heartRateProblem`). */
export function HeartRateFields({ lthr, maxHr, onChange }: HeartRateFieldsProps) {
  const problem = heartRateProblem(lthr, maxHr);
  return (
    <View>
      <View style={styles.twoUp}>
        <TextField
          style={styles.half}
          label="Threshold HR"
          optional
          value={lthr}
          onChangeText={(t) => onChange(t, maxHr)}
          placeholder="bpm"
          keyboardType="number-pad"
        />
        <TextField
          style={styles.half}
          label="Max HR"
          optional
          value={maxHr}
          onChangeText={(t) => onChange(lthr, t)}
          placeholder="bpm"
          keyboardType="number-pad"
        />
      </View>
      {problem && <FieldError message={problem} />}
    </View>
  );
}

const styles = StyleSheet.create({
  twoUp: { flexDirection: 'row', gap: 14 },
  half: { flex: 1 },
});
