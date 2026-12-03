import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { BottomSheet, Button, Text, TextField } from '@/components';
import { Shoe } from '@/components/icons';
import { Units } from '@/state/types';
import { kmFromUnits } from '@/state/units';
import { colors, alpha } from '@/theme';

// The server's limits (backend/running_shoes.py): it refuses anything past them.
const NAME_MAX_CHARS = 40;
const STARTING_KM_MAX = 2000;
const COUNTING_NOTE = "Runs from today on count toward these shoes, including one you've already done today.";

interface ShoeSheetProps {
  visible: boolean;
  /** Her current pair's name, or null before she adds one. */
  current: string | null;
  /** Her Units setting: "Already run" is typed in it and sent as km. */
  units: Units;
  busy: boolean;
  onDismiss: () => void;
  onSave: (name: string, startingKm: number) => void;
}

/** Add her shoes, or a new pair that replaces them: a name and how far they've already run. */
export function ShoeSheet({ visible, current, units, busy, onDismiss, onSave }: ShoeSheetProps) {
  const [name, setName] = useState('');
  const [already, setAlready] = useState('');
  const typed = already.trim() === '' ? 0 : Number(already.replace(',', '.'));
  const startingKm = Number.isFinite(typed) && typed >= 0 ? kmFromUnits(typed, units) : NaN;
  const canSave = name.trim() !== '' && startingKm <= STARTING_KM_MAX && !busy;

  const save = () => {
    onSave(name.trim(), startingKm);
    setName('');
    setAlready('');
  };

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <View style={styles.iconTile}>
        <Shoe size={24} color={colors.accentCyan} strokeWidth={1.8} />
      </View>
      <Text variant="h2" style={styles.title}>
        {current ? 'New pair' : 'Your shoes'}
      </Text>
      <Text variant="body" color="textSecondary" style={styles.copy}>
        {`${current ? `Replaces ${current}. ` : ''}${COUNTING_NOTE}`}
      </Text>

      <TextField
        label="Name"
        value={name}
        onChangeText={setName}
        placeholder="e.g. Cloudsurfer"
        maxLength={NAME_MAX_CHARS}
        style={styles.field}
      />
      <TextField
        label={`Already run (${units})`}
        optional
        value={already}
        onChangeText={setAlready}
        placeholder="0"
        keyboardType="decimal-pad"
        error={Number.isNaN(startingKm) || startingKm > STARTING_KM_MAX ? 'Enter a distance' : undefined}
        style={styles.field}
      />

      <Button label="Save" onPress={save} loading={busy} disabled={!canSave} style={styles.cta} />
      <Pressable style={styles.dismiss} onPress={onDismiss} hitSlop={6}>
        <Text variant="body" weight="600" color="textSecondary">
          Never mind
        </Text>
      </Pressable>
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  iconTile: {
    width: 52,
    height: 52,
    borderRadius: 14,
    backgroundColor: alpha.cyanTile,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 16,
  },
  title: { fontSize: 23, marginBottom: 8 },
  copy: { marginBottom: 22 },
  field: { marginBottom: 16 },
  cta: { marginTop: 10, marginBottom: 4 },
  dismiss: { alignItems: 'center', paddingVertical: 12 },
});
