import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { randomUUID } from 'expo-crypto';
import { BottomSheet, Button, Chip, Text } from '@/components';
import { Plus } from '@/components/icons';
import { addRun } from '@/api/server';
import { addableDays, MINUTE_CHOICES, TODAY_NOTE } from '@/features/plan/addRunView';
import { useServerChange } from '@/features/useServerChange';
import { colors, alpha } from '@/theme';

interface AddRunSheetProps {
  visible: boolean;
  onDismiss: () => void;
  /** ISO dates from the Plan reply. */
  addFrom: string;
  today: string;
  /** After an add (or a refused one), to reload the plan. */
  onChanged: () => void;
}

/** Add-a-run bottom sheet: pick a day and minutes; it's saved as an easy run and reaches the watch that night. */
export function AddRunSheet({ visible, onDismiss, addFrom, today, onChanged }: AddRunSheetProps) {
  const days = addableDays(addFrom, today);
  const [date, setDate] = useState<string | null>(null);
  const [minutes, setMinutes] = useState(30);
  // Made once per run she adds and kept across retries, so a retry after a lost reply never saves a second run.
  const [runId, setRunId] = useState(() => randomUUID());
  const { run, busy } = useServerChange(onChanged);
  const chosen = date && days.some((d) => d.date === date) ? date : days[0]?.date;

  const add = async () => {
    if (!chosen) return;
    const ok = await run(
      async () => {
        await addRun({ id: runId, date: chosen, minutes });
      },
      "That day can't take another run. Pick another day.",
      "Couldn't add your run. Try again.",
    );
    if (ok) {
      setRunId(randomUUID());
      setDate(null);
      onDismiss();
    }
  };

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <View style={styles.iconTile}>
        <Plus size={24} color={colors.accentCyan} strokeWidth={2.2} />
      </View>
      <Text variant="h2" style={styles.title}>
        Add a run
      </Text>
      <Text variant="body" color="textSecondary" style={styles.copy}>
        An easy run, on your watch after the 10pm check. It doesn't change your plan.
      </Text>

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
      <View style={styles.chips}>
        {MINUTE_CHOICES.map((m) => (
          <Chip key={m} label={`${m} min`} equal selected={minutes === m} onPress={() => setMinutes(m)} />
        ))}
      </View>

      <Button label="Add run" onPress={add} loading={busy} disabled={!chosen} style={styles.cta} />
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
  label: { marginBottom: 10 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 12 },
  note: { marginBottom: 22 },
  cta: { marginTop: 10, marginBottom: 4 },
  dismiss: { alignItems: 'center', paddingVertical: 12 },
});
