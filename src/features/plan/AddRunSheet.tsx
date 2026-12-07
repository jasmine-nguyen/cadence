import React, { useRef, useState } from 'react';
import { View, StyleSheet } from 'react-native';
import { randomUUID } from 'expo-crypto';
import { BottomSheet, Button, Chip, SegmentedControl, SheetDismiss, SheetHeader, Text } from '@/components';
import { Plus } from '@/components/icons';
import { addRun, AddRunBody } from '@/api/server';
import {
  addableDays,
  addRunBody,
  DISTANCE_CHOICES,
  MINUTE_CHOICES,
  noDayNote,
  retryOrNewRun,
  RunLength,
  TODAY_NOTE,
} from '@/features/plan/addRunView';
import { useServerChange } from '@/features/useServerChange';
import { Units } from '@/state/types';
import { colors, alpha } from '@/theme';

interface AddRunSheetProps {
  visible: boolean;
  onDismiss: () => void;
  /** ISO dates from the Plan reply. */
  earliestChangeDate: string;
  today: string;
  firstPlanDay: string;
  lastPlanDay: string;
  /** Her Units setting: distance choices are in it, and sent as km. */
  units: Units;
  /** After an add (or a refused one), to reload the plan. */
  onChanged: () => void;
}

const LENGTHS = [
  { value: 'time', label: 'Time' },
  { value: 'distance', label: 'Distance' },
] as const;

/**
 * Add-a-run bottom sheet: pick a day and minutes or a distance; it's saved as an easy run and reaches the watch
 * that night.
 */
export function AddRunSheet({
  visible,
  onDismiss,
  earliestChangeDate,
  today,
  firstPlanDay,
  lastPlanDay,
  units,
  onChanged,
}: AddRunSheetProps) {
  const days = addableDays(earliestChangeDate, today, firstPlanDay, lastPlanDay);
  const [date, setDate] = useState<string | null>(null);
  const [length, setLength] = useState<RunLength>('time');
  const [minutes, setMinutes] = useState(30);
  const [distance, setDistance] = useState(3);
  // The last attempt that didn't save: an identical retry sends it again, with its id.
  const failedTry = useRef<AddRunBody | null>(null);
  const { run, busy } = useServerChange(onChanged);
  const chosen = date && days.some((d) => d.date === date) ? date : days[0]?.date;

  const add = async () => {
    if (!chosen) return;
    const body = retryOrNewRun(
      failedTry.current,
      addRunBody(randomUUID(), chosen, length, length === 'time' ? minutes : distance, units),
    );
    failedTry.current = body;
    const ok = await run(
      async () => {
        await addRun(body);
      },
      "That day can't take another run. Pick another day.",
      "Couldn't add your run. Try again.",
    );
    if (ok) {
      failedTry.current = null;
      setDate(null);
      onDismiss();
    }
  };

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<Plus size={24} color={colors.accentCyan} strokeWidth={2.2} />}
        tileColor={alpha.cyanTile}
        title="Add a run"
        copy="An easy run, on your watch after the 10pm check. It doesn't change your plan."
      />

      {days.length === 0 ? (
        <Text variant="body" color="textSecondary" style={styles.note}>
          {noDayNote(earliestChangeDate, firstPlanDay)}
        </Text>
      ) : (
        <>
          <Text variant="overline" color="textMuted" style={styles.label}>
            Which day?
          </Text>
          <View style={styles.chips}>
            {days.map((d) => (
              <Chip key={d.date} label={d.label} selected={chosen === d.date} onPress={() => setDate(d.date)} />
            ))}
          </View>
          <Text variant="meta" color="textSecondary" style={styles.note}>
            {TODAY_NOTE}
          </Text>

          <Text variant="overline" color="textMuted" style={styles.label}>
            How long?
          </Text>
          <View style={styles.toggle}>
            <SegmentedControl options={LENGTHS} value={length} onChange={setLength} />
          </View>
          <View style={styles.chips}>
            {length === 'time'
              ? MINUTE_CHOICES.map((m) => (
                  <Chip key={m} label={`${m} min`} equal selected={minutes === m} onPress={() => setMinutes(m)} />
                ))
              : DISTANCE_CHOICES.map((n) => (
                  <Chip key={n} label={`${n} ${units}`} equal selected={distance === n} onPress={() => setDistance(n)} />
                ))}
          </View>

          <Button label="Add run" onPress={add} loading={busy} disabled={!chosen} style={styles.cta} />
        </>
      )}
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  label: { marginBottom: 10 },
  toggle: { marginBottom: 12 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 12 },
  note: { marginBottom: 22 },
  cta: { marginTop: 10, marginBottom: 4 },
});
