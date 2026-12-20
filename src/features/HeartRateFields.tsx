import React from 'react';
import { StyleSheet, View } from 'react-native';
import { FieldError, TextField } from '@/components';
import { heartRateCheck } from '@/state/heartRate';

interface HeartRateFieldsProps {
  lthr: string;
  maxHr: string;
  onChange: (lthr: string, maxHr: string) => void;
}

/** Her threshold and max heart rate side by side: the box at fault in red, one hint under the pair (`heartRateCheck`). */
export function HeartRateFields({ lthr, maxHr, onChange }: HeartRateFieldsProps) {
  const check = heartRateCheck(lthr, maxHr);
  return (
    <View>
      <View style={styles.twoUp}>
        <TextField
          style={styles.half}
          label="Threshold HR"
          optional
          value={lthr}
          onChangeText={(t) => onChange(t, maxHr)}
          invalid={check?.lthr}
          placeholder="bpm"
          keyboardType="number-pad"
        />
        <TextField
          style={styles.half}
          label="Max HR"
          optional
          value={maxHr}
          onChangeText={(t) => onChange(lthr, t)}
          invalid={check?.maxHr}
          placeholder="bpm"
          keyboardType="number-pad"
        />
      </View>
      {check && <FieldError message={check.message} />}
    </View>
  );
}

const styles = StyleSheet.create({
  twoUp: { flexDirection: 'row', gap: 14 },
  half: { flex: 1 },
});
