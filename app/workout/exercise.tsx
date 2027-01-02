import React from 'react';
import { View, StyleSheet } from 'react-native';
import { useLocalSearchParams } from 'expo-router';
import { Text } from '@/components';
import { BarChart3, Dumbbell } from '@/components/icons';
import { fetchExerciseHistory } from '@/api/server';
import { reloadFailed } from '@/api/serverLoadState';
import { useServerData } from '@/api/useServerData';
import { Bars } from '@/features/insights/MetricCards';
import { doneSetLines } from '@/features/workout/strengthView';
import { isGone, WorkoutListHeading, WorkoutPageLoading, WorkoutPageShell } from '@/features/workout/WorkoutPage';
import { NumberedCard } from '@/features/workout/WorkoutSteps';
import { dayMonth } from '@/state/dates';
import { historyBars, needsLine, setLabel } from '@/state/strengthProgress';
import { screenPadding } from '@/theme';

/**
 * One exercise's history (opened from a gain on Insights' Strength card or a done strength day's exercise): her best
 * set, each session's best over time and her last few sessions. Weights are kg, never her Units; read-only.
 */
export default function ExerciseHistory() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const result = useServerData(() => fetchExerciseHistory(id));
  const { data, error, reload } = result;

  if (!data || isGone(error)) {
    return (
      <WorkoutPageLoading
        result={result}
        goneTitle="No sessions of this exercise yet"
        goneMessage="Its history shows after your next session of it."
      />
    );
  }

  const bars = historyBars(data.points);
  return (
    <WorkoutPageShell
      onReloadFailed={reloadFailed(result) ? reload : undefined}
      heading={
        <>
          <Text variant="h1Large">{data.title}</Text>
          {data.best ? (
            <Text variant="body" color="textSecondary" style={styles.best}>
              {`Best set: ${setLabel(data.best)}`}
            </Text>
          ) : null}
          {data.sessionsNeeded > 0 ? (
            <Text variant="bodySmall" color="textSecondary" style={styles.best}>
              {needsLine(data.sessionsNeeded)}
            </Text>
          ) : null}
        </>
      }
    >
      {bars.length ? (
        <>
          <WorkoutListHeading icon={BarChart3} label="Weight and reps over time" />
          <View style={styles.chart}>
            <Bars
              heights={bars.map((bar) => bar.height)}
              height={80}
              labels={bars.map((bar) => bar.label)}
              captions={bars.map((bar) => bar.caption)}
            />
          </View>
        </>
      ) : null}

      <WorkoutListHeading icon={Dumbbell} label="Last sessions" />
      <View style={styles.sessions}>
        {data.recent.map((session, index) => (
          <NumberedCard key={session.workoutId} index={index + 1}>
            <Text variant="bodySmall" weight="600">
              {dayMonth(session.date)}
            </Text>
            {doneSetLines(session.sets.map((set) => ({ ...set, targetReps: null }))).map((line, i) => (
              <Text key={i} variant="meta" color="textSecondary" style={styles.setLine}>
                {line.load}
              </Text>
            ))}
          </NumberedCard>
        ))}
      </View>
    </WorkoutPageShell>
  );
}

const styles = StyleSheet.create({
  best: { marginTop: 6 },
  chart: { paddingHorizontal: screenPadding.content, marginTop: 14 },
  sessions: { paddingHorizontal: screenPadding.content, marginTop: 10, gap: 10 },
  setLine: { marginTop: 3 },
});
