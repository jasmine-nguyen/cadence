import React from 'react';
import { View, StyleSheet, ViewStyle, StyleProp } from 'react-native';
import type { LucideIcon } from 'lucide-react-native';
import { colors } from '@/theme';
import { Card } from './Card';
import { Text } from './Text';

/** A briefing header: a cyan icon and an overline label ("Why today", "Nice work", "How it should feel"). */
export function BriefingHeader({ icon: Icon, label }: { icon: LucideIcon; label: string }) {
  return (
    <View style={styles.header}>
      <Icon size={16} color={colors.accentCyan} strokeWidth={1.9} />
      <Text variant="overline" color="accentCyan" style={styles.label}>
        {label}
      </Text>
    </View>
  );
}

/** An inset briefing panel under a BriefingHeader (Today's Why today, How it should feel). */
export function BriefingPanel({
  icon,
  label,
  surface = 'cardInsetDeep',
  style,
  children,
}: {
  icon: LucideIcon;
  label: string;
  surface?: 'card' | 'cardInsetDeep';
  style?: StyleProp<ViewStyle>;
  children: React.ReactNode;
}) {
  return (
    <Card surface={surface} radius={14} padding={14} style={style}>
      <BriefingHeader icon={icon} label={label} />
      {children}
    </Card>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 7 },
  label: { letterSpacing: 0.4 },
});
