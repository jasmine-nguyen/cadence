import React, { useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { useRouter } from 'expo-router';
import { SegmentedControl, Text } from '@/components';
import type { StrengthProgress } from '@/api/server';
import { chartBars, gainLine, needsLine, noGainLine, strengthHeadline } from '@/state/strengthProgress';
import { Bars } from './MetricCards';
import { colors, radius as radii } from '@/theme';

type Period = 'weeks' | 'months';
const PERIODS = [
  { value: 'weeks', label: 'Weeks' },
  { value: 'months', label: 'Months' },
] as const;

/**
 * Strength — this week's sessions and kg, kg lifted per week or month with sessions under each bar, then her
 * biggest gains (each opens its exercise page) or what the card still needs. Weights are kg, never her Units.
 */
export function StrengthCard({ data }: { data: StrengthProgress }) {
  const router = useRouter();
  const [period, setPeriod] = useState<Period>('weeks');
  const bars = chartBars(data[period], period);
  return (
    <View style={styles.card}>
      <Text variant="bodySmall" weight="600" color="textSecondary">
        Strength
      </Text>
      <Text variant="body" weight="600" style={styles.headline}>
        {strengthHeadline(data)}
      </Text>
      <View style={styles.switch}>
        <SegmentedControl options={PERIODS} value={period} onChange={setPeriod} />
      </View>
      <Bars
        heights={bars.map((bar) => bar.height)}
        height={60}
        labels={bars.map((bar) => bar.label)}
        captions={bars.map((bar) => bar.caption)}
      />
      <View style={styles.gains}>
        {data.gains.length > 0 ? (
          data.gains.map((gain) => {
            const line = gainLine(gain);
            return (
              <Pressable
                key={gain.exerciseId}
                accessibilityRole="button"
                accessibilityLabel={line}
                onPress={() => router.push(`/workout/exercise?id=${gain.exerciseId}`)}
                style={styles.gainRow}
              >
                <Text variant="bodySmall" color="accentGreen">
                  {line}
                </Text>
              </Pressable>
            );
          })
        ) : (
          <Text variant="meta" color="textSecondary">
            {data.sessionsNeeded > 0 ? needsLine(data.sessionsNeeded) : noGainLine()}
          </Text>
        )}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  card: {
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 16,
    paddingHorizontal: 18,
  },
  headline: { marginTop: 6 },
  switch: { marginTop: 12 },
  gains: { marginTop: 14, gap: 4 },
  gainRow: { paddingVertical: 6 },
});
