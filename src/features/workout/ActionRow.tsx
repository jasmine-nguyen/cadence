import React from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { Text } from '@/components';
import { ArrowRight, Check } from '@/components/icons';
import { colors, alpha } from '@/theme';

/** One circle with its label in two lines under it. */
function ActionButton({
  icon,
  label,
  accessibilityLabel,
  color,
  ring,
  busy,
  onPress,
}: {
  icon: React.ReactNode;
  label: string;
  accessibilityLabel: string;
  color: 'red' | 'accentGreen';
  ring: string;
  busy: boolean;
  onPress: () => void;
}) {
  return (
    <Pressable
      style={[styles.action, busy && styles.busy]}
      onPress={onPress}
      disabled={busy}
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel}
      accessibilityState={{ disabled: busy }}
    >
      <View style={[styles.circle, { borderColor: ring }]}>{icon}</View>
      <Text variant="overline" weight="600" color={color} center style={styles.label}>
        {label}
      </Text>
    </Pressable>
  );
}

/** Circular icon actions: MARK DONE (green, strength days) and SKIP WORKOUT (red), each shown when given, and disabled
 * while either is saving (`busy`). Warm-up stretches, add route and link activity are designed but have no spec yet, so
 * they're left out until they do. */
export function ActionRow({
  onSkip,
  onMarkDone,
  busy = false,
}: {
  onSkip?: () => void;
  onMarkDone?: () => void;
  busy?: boolean;
}) {
  return (
    <View style={styles.row}>
      {onMarkDone ? (
        <ActionButton
          icon={<Check size={20} color={colors.accentGreen} strokeWidth={2} />}
          label={'MARK\nDONE'}
          accessibilityLabel="Mark done"
          color="accentGreen"
          ring={colors.accentGreen}
          busy={busy}
          onPress={onMarkDone}
        />
      ) : null}
      {onSkip ? (
        <ActionButton
          icon={<ArrowRight size={20} color={colors.red} strokeWidth={1.7} />}
          label={'SKIP\nWORKOUT'}
          accessibilityLabel="Skip workout"
          color="red"
          ring={alpha.redRing}
          busy={busy}
          onPress={onSkip}
        />
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', justifyContent: 'space-between', paddingHorizontal: 14, marginTop: 18 },
  action: { flex: 1, alignItems: 'center', gap: 7 },
  circle: {
    width: 46,
    height: 46,
    borderRadius: 23,
    borderWidth: 1.5,
    alignItems: 'center',
    justifyContent: 'center',
  },
  busy: { opacity: 0.4 },
  label: { fontSize: 10, letterSpacing: 0.3, lineHeight: 13 },
});
