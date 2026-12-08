import React from 'react';
import { View, StyleSheet, ViewStyle, StyleProp } from 'react-native';
import { Card, Text } from '@/components';
import { MessageCircle } from '@/components/icons';
import { colors } from '@/theme';

/** "How it should feel": the beginner tips (`runGuidance`) for an easy or walk/run session, on Today's card and
 * Workout Detail, with Workout Detail's optional no-heart-rate note under them. */
export function RunFeelGuidance({
  tips,
  note,
  surface = 'cardInsetDeep',
  style,
}: {
  tips: string[];
  note?: string | null;
  surface?: 'card' | 'cardInsetDeep';
  style?: StyleProp<ViewStyle>;
}) {
  return (
    <Card surface={surface} radius={14} padding={14} style={style}>
      <View style={styles.header}>
        <MessageCircle size={16} color={colors.accentCyan} strokeWidth={1.9} />
        <Text variant="overline" color="accentCyan" style={styles.label}>
          How it should feel
        </Text>
      </View>
      <View style={styles.tips}>
        {tips.map((tip) => (
          <Text key={tip} variant="bodySmall">
            {tip}
          </Text>
        ))}
      </View>
      {note ? (
        <Text variant="meta" color="textSecondary" style={styles.note}>
          {note}
        </Text>
      ) : null}
    </Card>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 7 },
  label: { letterSpacing: 0.4 },
  tips: { gap: 6 },
  note: { marginTop: 10 },
});
