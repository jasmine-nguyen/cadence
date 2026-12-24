import React from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { Text } from '@/components';
import { ArrowRight, Check } from '@/components/icons';
import { colors, alpha } from '@/theme';

interface Action {
  key: string;
  /** In two lines under the circle. */
  label: string;
  accessibilityLabel: string;
  icon: React.ReactNode;
  color: 'red' | 'accentGreen';
  ring: string;
  onPress: () => void;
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
  const actions: Action[] = [];
  if (onMarkDone) {
    actions.push({
      key: 'done',
      label: 'MARK\nDONE',
      accessibilityLabel: 'Mark done',
      icon: <Check size={20} color={colors.accentGreen} strokeWidth={2} />,
      color: 'accentGreen',
      ring: colors.accentGreen,
      onPress: onMarkDone,
    });
  }
  if (onSkip) {
    actions.push({
      key: 'skip',
      label: 'SKIP\nWORKOUT',
      accessibilityLabel: 'Skip workout',
      icon: <ArrowRight size={20} color={colors.red} strokeWidth={1.7} />,
      color: 'red',
      ring: alpha.redRing,
      onPress: onSkip,
    });
  }

  return (
    <View style={styles.row}>
      {actions.map((a) => (
        <Pressable
          key={a.key}
          style={[styles.action, busy && styles.busy]}
          onPress={a.onPress}
          disabled={busy}
          accessibilityRole="button"
          accessibilityLabel={a.accessibilityLabel}
          accessibilityState={{ disabled: busy }}
        >
          <View style={[styles.circle, { borderColor: a.ring }]}>{a.icon}</View>
          <Text variant="overline" weight="600" color={a.color} center style={styles.label}>
            {a.label}
          </Text>
        </Pressable>
      ))}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', justifyContent: 'space-between' },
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
