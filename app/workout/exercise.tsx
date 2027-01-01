import React from 'react';
import { View, StyleSheet } from 'react-native';
import { useLocalSearchParams } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import {
  BackButton,
  ErrorBanner,
  HeroGradient,
  ScreenScroll,
  SERVER_ERROR,
  Text,
  useHeaderTopPadding,
  useTopRightClearance,
} from '@/components';
import { BarChart3, Dumbbell } from '@/components/icons';
import { fetchExerciseHistory } from '@/api/server';
import { reloadFailed } from '@/api/serverLoadState';
import { useServerData } from '@/api/useServerData';
import { Bars } from '@/features/insights/MetricCards';
import { doneSetLines } from '@/features/workout/strengthView';
import { isGone, WorkoutListHeading, WorkoutPageLoading } from '@/features/workout/WorkoutPage';
import { NumberedCard } from '@/features/workout/WorkoutSteps';
import { dayMonth } from '@/state/dates';
import { bestSetLine, historyBars, needsLine } from '@/state/strengthProgress';
import { centredColumn, colors, contentWidth, screenPadding } from '@/theme';

/**
 * One exercise's history (opened from a gain on Insights' Strength card or a done strength day's exercise): her best
 * set, each session's best over time and her last few sessions. Weights are kg, never her Units; read-only.
 */
export default function ExerciseHistory() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const result = useServerData(() => fetchExerciseHistory(id));
  const { data, error, reload } = result;
  const insets = useSafeAreaInsets();
  const paddingTop = useHeaderTopPadding(8);
  const clearance = useTopRightClearance();

  if (!data || isGone(error)) {
    return <WorkoutPageLoading result={result} goneTitle="No sessions of this exercise yet" />;
  }

  const bars = historyBars(data.points);
  return (
    <View style={styles.root}>
      <ScreenScroll contentContainerStyle={{ paddingTop, paddingBottom: insets.bottom + 32 }}>
        <HeroGradient height={210} />
        <View style={styles.column}>
          <View style={styles.topBar}>
            <BackButton color={colors.text} />
          </View>

          {reloadFailed(result) ? <ErrorBanner {...SERVER_ERROR} onRetry={reload} style={styles.banner} /> : null}

          <View style={[styles.titleBlock, clearance]}>
            <Text variant="h1Large">{data.title}</Text>
            {data.best ? (
              <Text variant="body" color="textSecondary" style={styles.best}>
                {bestSetLine(data.best)}
              </Text>
            ) : null}
            {data.sessionsNeeded > 0 ? (
              <Text variant="bodySmall" color="textSecondary" style={styles.best}>
                {needsLine(data.sessionsNeeded)}
              </Text>
            ) : null}
          </View>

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
        </View>
      </ScreenScroll>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  column: centredColumn(contentWidth.page),
  topBar: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 22, paddingTop: 12 },
  banner: { marginHorizontal: screenPadding.content, marginTop: 16 },
  titleBlock: { paddingHorizontal: 22, paddingTop: 22 },
  best: { marginTop: 6 },
  chart: { paddingHorizontal: screenPadding.content, marginTop: 14 },
  sessions: { paddingHorizontal: screenPadding.content, marginTop: 10, gap: 10 },
  setLine: { marginTop: 3 },
});
