import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { BottomSheet, Text, Chip, SheetDismiss, SheetHeader } from '@/components';
import { Pause } from '@/components/icons';
import { PauseDuration } from '@/state/types';
import { colors, radius as radii, shadows } from '@/theme';

const DURATIONS: { value: PauseDuration; label: string }[] = [
  { value: '1week', label: '1 week' },
  { value: '2weeks', label: '2 weeks' },
  { value: 'until-resume', label: 'Until I resume' },
];

interface PausePlanSheetProps {
  visible: boolean;
  onDismiss: () => void;
  onConfirm: (duration: PauseDuration) => void;
  /** A pause is on its way to the server: confirm is disabled. */
  busy?: boolean;
}

/** Pause-plan bottom sheet — duration + confirm (gold). Shared by Plan + Settings. */
export function PausePlanSheet({ visible, onDismiss, onConfirm, busy = false }: PausePlanSheetProps) {
  const [duration, setDuration] = useState<PauseDuration>('2weeks');

  return (
    <BottomSheet visible={visible} onDismiss={onDismiss}>
      <SheetHeader
        icon={<Pause size={26} color={colors.gold} fill={colors.gold} strokeWidth={0} />}
        tileColor="rgba(224,175,104,0.15)"
        title="Pause your plan?"
        copy={[
          "We'll hold your schedule and stop reminders. Resume any time — the remaining weeks shift forward from " +
            'the day you come back.',
          'Runs come off your watch at the next 10pm check.',
        ]}
      />

      <Text variant="overline" color="textMuted" style={styles.label}>
        For how long?
      </Text>
      <View style={styles.chips}>
        {DURATIONS.map((d) => (
          <Chip
            key={d.value}
            label={d.label}
            equal
            selected={duration === d.value}
            selectedColor={colors.gold}
            onPress={() => setDuration(d.value)}
          />
        ))}
      </View>

      <Pressable
        onPress={() => onConfirm(duration)}
        disabled={busy}
        accessibilityState={{ disabled: busy }}
        style={({ pressed }) => [styles.cta, (pressed || busy) && styles.pressed]}
      >
        <Text variant="button" color="onAccent" style={styles.ctaLabel}>
          Pause plan
        </Text>
      </Pressable>
      <SheetDismiss onPress={onDismiss} />
    </BottomSheet>
  );
}

const styles = StyleSheet.create({
  label: { marginBottom: 10 },
  chips: { flexDirection: 'row', gap: 8, marginBottom: 22 },
  cta: {
    backgroundColor: colors.gold,
    borderRadius: 15,
    paddingVertical: 16,
    alignItems: 'center',
    marginBottom: 4,
    ...shadows.goldGlow,
  },
  ctaLabel: { fontSize: 16 },
  pressed: { opacity: 0.85 },
});
