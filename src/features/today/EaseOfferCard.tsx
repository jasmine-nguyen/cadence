import React from 'react';
import { View, StyleSheet } from 'react-native';
import { Button, Card, Text } from '@/components';
import { radius as radii } from '@/theme';

/**
 * Today's offer to ease the plan, shown when 2 of her last 3 rated runs felt hard: hold next week or slow the
 * pace (both on Plan), or "Not now" to hide it until 2 more hard ratings.
 */
export function EaseOfferCard({
  onHold,
  onSlowPace,
  onDismiss,
  busy,
}: {
  onHold: () => void;
  onSlowPace: () => void;
  onDismiss: () => void;
  busy: boolean;
}) {
  return (
    <Card radius={radii.card} padding={18} style={styles.card}>
      <Text variant="cardTitle" style={styles.title}>
        Runs have felt tough lately. Ease the plan?
      </Text>
      <View style={styles.actions}>
        <Button label="Hold next week" full={false} onPress={onHold} style={styles.action} />
        <Button label="Slow the pace" variant="secondary" full={false} onPress={onSlowPace} style={styles.action} />
      </View>
      <Button label="Not now" variant="outline" onPress={onDismiss} disabled={busy} loading={busy} />
    </Card>
  );
}

const styles = StyleSheet.create({
  card: { marginTop: 14 },
  title: { marginBottom: 14 },
  actions: { flexDirection: 'row', gap: 10, marginBottom: 10 },
  action: { flex: 1, paddingVertical: 13, borderRadius: 12 },
});
