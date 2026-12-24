import React, { useMemo } from 'react';
import { View, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { Text } from '@/components';
import { FileText } from '@/components/icons';
import { fetchWorkout, skipWorkout } from '@/api/server';
import { reloadFailed } from '@/api/serverLoadState';
import { useServerData } from '@/api/useServerData';
import { ActionRow } from '@/features/workout/ActionRow';
import { StepBlock } from '@/features/workout/WorkoutSteps';
import { RunFeelGuidance } from '@/features/workout/RunFeelGuidance';
import { SkipSheet } from '@/features/workout/SkipSheet';
import { useSkip } from '@/features/workout/useSkip';
import { WatchGuidance } from '@/features/workout/WatchGuidance';
import { isGone, WorkoutListHeading, WorkoutPage, WorkoutPageLoading } from '@/features/workout/WorkoutPage';
import { WorkoutView, workoutViewFromReply, workoutViewFromSeed } from '@/features/workout/workoutView';
import { useWeather } from '@/features/useWeather';
import { useStore } from '@/state/store';
import { conditionIcon, weatherCard } from '@/state/weather';
import { SkipReason } from '@/state/types';
import { colors, radius as radii, screenPadding, alpha } from '@/theme';

/** Workout Detail: the run Today opened (by id), or the designed sample run without one (dev preview). */
export default function WorkoutDetail() {
  const { id } = useLocalSearchParams<{ id?: string }>();
  return id ? <ServerWorkout id={id} /> : <WorkoutScreen view={workoutViewFromSeed()} />;
}

/** Loads the run from the server; a spinner while it loads, an error view if it can't. */
function ServerWorkout({ id }: { id: string }) {
  const { settings } = useStore();
  const result = useServerData(() => fetchWorkout(id));
  const { data, error, reload } = result;
  // Only a still-planned run gets a forecast; it hides on any failure.
  const weather = useWeather(data?.status === 'planned' ? data.date : null);
  const replyView = useMemo(() => (data ? workoutViewFromReply(data, settings.units) : null), [data, settings.units]);

  if (replyView && !isGone(error)) {
    return (
      <WorkoutScreen
        view={{ ...replyView, weather: weather ? weatherCard(weather) : undefined }}
        id={id}
        onReloadFailed={reloadFailed({ data, error }) ? reload : undefined}
      />
    );
  }
  return <WorkoutPageLoading result={result} goneTitle="This run isn't in your plan any more" />;
}

/** The structured session: header, watch hint, skip, then warm-up, repeats and cool-down. */
function WorkoutScreen({
  view,
  id,
  onReloadFailed,
}: {
  view: WorkoutView;
  id?: string;
  /** Set when the latest reload failed: shows the server warning with Try again above the stale run. */
  onReloadFailed?: () => void;
}) {
  const router = useRouter();
  const WeatherIcon = conditionIcon(view.weather?.condition ?? 'cloudy');
  // Saved as skipped → back to Today, which reloads on focus and shows the rest-day card.
  // The sample run (no id) saves nothing.
  const skip = useSkip(
    id ? (reason: SkipReason) => skipWorkout(id, reason) : undefined,
    () => router.back(),
    "This run can't be skipped any more",
  );

  return (
    <WorkoutPage
      view={view}
      onReloadFailed={onReloadFailed}
      sheet={
        <SkipSheet
          visible={skip.open}
          onDismiss={skip.close}
          onConfirm={skip.confirm}
          busy={skip.busy}
          error={skip.error}
          watchNote={view.skipWatchNote}
        />
      }
    >
      {view.weather ? (
        <View style={styles.weatherCard}>
          <View style={styles.weatherTile}>
            <WeatherIcon size={20} color={colors.accentCyan} strokeWidth={1.9} />
          </View>
          <View style={styles.weatherText}>
            <Text variant="bodySmall" weight="600">
              {view.weather.summary}
            </Text>
            <Text variant="meta" color="textSecondary" style={styles.weatherDetail}>
              {view.weather.detail}
            </Text>
          </View>
        </View>
      ) : null}

      {view.watchHint ? <WatchGuidance style={styles.watchHint} /> : null}

      {view.canSkip ? (
        <View style={styles.actionWrap}>
          <ActionRow onSkip={skip.show} />
        </View>
      ) : null}

      {/* The steps come before the guidance, so they're near the top on a short screen (the Duo's outer one). */}
      <WorkoutListHeading icon={<FileText size={18} color={colors.text} strokeWidth={1.8} />} label="Steps" />

      <View style={styles.blocks}>
        {view.blocks.map((b) => (
          <StepBlock key={b.index} block={b} />
        ))}
      </View>

      {view.guidance ? (
        <RunFeelGuidance guidance={view.guidance} showNote surface="card" style={styles.guidance} />
      ) : null}
    </WorkoutPage>
  );
}

const styles = StyleSheet.create({
  weatherCard: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 13,
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 15,
    paddingHorizontal: 16,
    marginHorizontal: screenPadding.content,
    marginTop: 18,
  },
  weatherTile: {
    width: 38,
    height: 38,
    borderRadius: 10,
    backgroundColor: alpha.cyanTile,
    alignItems: 'center',
    justifyContent: 'center',
  },
  weatherText: { flex: 1 },
  weatherDetail: { marginTop: 2 },
  watchHint: { marginHorizontal: screenPadding.content, marginTop: 12 },
  guidance: { marginHorizontal: screenPadding.content, marginTop: 18 },
  actionWrap: { paddingHorizontal: 14, marginTop: 18 },
  blocks: { paddingHorizontal: screenPadding.content, marginTop: 10, gap: 10 },
});
