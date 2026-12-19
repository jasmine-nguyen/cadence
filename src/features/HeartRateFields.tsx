import React from 'react';
import { StyleSheet, View } from 'react-native';
import { Text, TextField } from '@/components';
import { AlertTriangle } from '@/components/icons';
import { heartRateProblem } from '@/state/heartRate';
import { colors } from '@/theme';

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
      {problem && (
        <View style={styles.hint}>
          <AlertTriangle size={15} color={colors.red} strokeWidth={2} />
          <Text variant="meta" weight="500" color="red">
            {problem}
          </Text>
        </View>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  twoUp: { flexDirection: 'row', gap: 14 },
  half: { flex: 1 },
  hint: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 8 },
});
