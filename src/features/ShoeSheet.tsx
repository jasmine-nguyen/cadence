import React, { useState } from 'react';
import { StyleSheet } from 'react-native';
import { BottomSheet, Button, SheetDismiss, SheetHeader, TextField } from '@/components';
import { Shoe } from '@/components/icons';
import { Units } from '@/state/types';
import { formatShoeDistance, kmFromUnits } from '@/state/units';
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
      <SheetHeader
        icon={<Shoe size={24} color={colors.accentCyan} strokeWidth={1.8} />}
        tileColor={alpha.cyanTile}
        title={current ? 'New pair' : 'Your shoes'}
        copy={`${current ? `Replaces ${current}. ` : ''}${COUNTING_NOTE}`}
      />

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
        error={
          Number.isNaN(startingKm)
            ? 'Enter a distance'
            : startingKm > STARTING_KM_MAX
              ? `Up to ${formatShoeDistance(STARTING_KM_MAX, units)}`
              : undefined
        }
        style={styles.field}
      />

      <Button label="Save" onPress={save} loading={busy} disabled={!canSave} style={styles.cta} />
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  field: { marginBottom: 16 },
  cta: { marginTop: 10, marginBottom: 4 },
});
