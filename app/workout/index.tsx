import React, { useState } from 'react';
import { View, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { LinearGradient } from 'expo-linear-gradient';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Text, BackButton, ScreenScroll, ServerLoadState, ErrorBanner, SERVER_ERROR } from '@/components';
import { Share, FileText } from '@/components/icons';
import { fetchWorkout, loginRefused, ServerError, skipWorkout } from '@/api/server';
import { reloadFailed, serverLoadState } from '@/api/serverLoadState';
import { useServerData } from '@/api/useServerData';
import { ActionRow } from '@/features/workout/ActionRow';
import { StepBlock } from '@/features/workout/WorkoutSteps';
import { SkipSheet } from '@/features/workout/SkipSheet';
import { WatchGuidance } from '@/features/workout/WatchGuidance';
import { WorkoutView, workoutViewFromReply, workoutViewFromSeed } from '@/features/workout/workoutView';
import { useWeather } from '@/features/useWeather';
import { useStore } from '@/state/store';
import { conditionIcon, weatherCard } from '@/state/weather';
import { SkipReason } from '@/state/types';
import { colors, radius as radii, screenPadding, alpha } from '@/theme';

const GRADIENT_HEIGHT = 210;

/** Workout Detail: the run Today opened (by id), or the designed sample run without one (dev preview). */
export default function WorkoutDetail() {
  const { id } = useLocalSearchParams<{ id?: string }>();
  return id ? <ServerWorkout id={id} /> : <WorkoutScreen view={workoutViewFromSeed()} />;
}

/** Loads the run from the server; a spinner while it loads, an error view if it can't. */
function ServerWorkout({ id }: { id: string }) {
  const insets = useSafeAreaInsets();
  const { settings } = useStore();
  const { data, error, reload } = useServerData(() => fetchWorkout(id));
  // Only a still-planned run gets a forecast; it hides on any failure.
  const weather = useWeather(data?.status === 'planned' ? data.date : null);

  // A run replaced or removed since Today loaded is gone for good: no Try again, even over stale data.
  const gone = error instanceof ServerError && error.status === 404;
  if (data && !gone) {
    return (
      <WorkoutScreen
        view={{ ...workoutViewFromReply(data, settings.units), weather: weather ? weatherCard(weather) : undefined }}
        id={id}
        onReloadFailed={reloadFailed({ data, error }) ? reload : undefined}
      />
    );
  }
  return (
    <View style={[styles.root, { paddingTop: insets.top + 8 }]}>
      <View style={styles.topBar}>
        <BackButton color={colors.text} />
      </View>
      <ServerLoadState
        state={gone ? 'empty' : serverLoadState({ data, error }) === 'error' ? 'error' : 'loading'}
        onRetry={reload}
        empty={{ title: "This run isn't in your plan any more", message: 'Go back to see your plan.', titleVariant: 'h2' }}
      />
    </View>
  );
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
  const insets = useSafeAreaInsets();
  const { signOut } = useStore();
  const [skipOpen, setSkipOpen] = useState(false);
  const [skipping, setSkipping] = useState(false);
  const [skipError, setSkipError] = useState<string | null>(null);
  const WeatherIcon = conditionIcon(view.weather?.condition ?? 'cloudy');

  // Saved as skipped → back to Today, which reloads on focus and shows the rest-day card.
  // The sample run (no id) saves nothing. A failed save keeps the sheet open with the reason.
  const onConfirmSkip = async (reason: SkipReason) => {
    if (id) {
      setSkipping(true);
      setSkipError(null);
      try {
        await skipWorkout(id, reason);
      } catch (e) {
        setSkipping(false);
        if (loginRefused(e)) {
          await signOut();
          return;
        }
        const refused = e instanceof ServerError && e.status === 409;
        setSkipError(refused ? "This run can't be skipped any more" : e instanceof Error ? e.message : String(e));
        return;
      }
      setSkipping(false);
    }
    setSkipOpen(false);
    router.back();
  };

  const closeSkip = () => {
    setSkipOpen(false);
    setSkipError(null);
  };

  return (
    <View style={styles.root}>
      <LinearGradient
        colors={['#1e3a44', '#22402f', colors.bg]}
        locations={[0, 0.55, 1]}
        start={{ x: 0.15, y: 0 }}
        end={{ x: 0.85, y: 1 }}
        style={[styles.gradient, { height: GRADIENT_HEIGHT }]}
      />

      <ScreenScroll
        contentContainerStyle={{ paddingTop: insets.top + 8, paddingBottom: insets.bottom + 32 }}
      >
        <View style={styles.topBar}>
          <View style={styles.topLeft}>
            <BackButton color={colors.text} />
            <Text variant="cardTitle" weight="700">
              {view.weekLabel}
            </Text>
          </View>
          <Share size={22} color={colors.text} strokeWidth={1.8} />
        </View>

        {onReloadFailed ? (
          <ErrorBanner {...SERVER_ERROR} onRetry={onReloadFailed} style={styles.reloadBanner} />
        ) : null}

        <View style={styles.titleBlock}>
          <View style={styles.dateRow}>
            <Text variant="overline" weight="700" color="textSecondary" style={styles.dateText}>
              {view.dateLabel}
            </Text>
            <Text variant="overline" weight="700" color="accentCyan" style={styles.dateText}>
              {`  · ${view.weekdayLabel}`}
            </Text>
          </View>
          <Text variant="h1Large" style={styles.title}>
            {view.title}
          </Text>
          <Text variant="body" color="textSecondary">
            {view.meta}
          </Text>
          {view.skippedNote ? (
            <Text variant="bodySmall" weight="600" color="textSecondary" style={styles.skippedNote}>
              {view.skippedNote}
            </Text>
          ) : null}
        </View>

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

        <WatchGuidance style={styles.watchHint} />

        {view.canSkip ? (
          <View style={styles.actionWrap}>
            <ActionRow onSkip={() => setSkipOpen(true)} />
          </View>
        ) : null}

        <View style={styles.divider} />

        <View style={styles.descHead}>
          <FileText size={18} color={colors.text} strokeWidth={1.8} />
          <Text variant="cardTitle" weight="700">
            Description
          </Text>
        </View>

        <View style={styles.blocks}>
          {view.blocks.map((b) => (
            <StepBlock key={b.index} block={b} />
          ))}
        </View>
      </ScreenScroll>

      <SkipSheet
        visible={skipOpen}
        onDismiss={closeSkip}
        onConfirm={onConfirmSkip}
        busy={skipping}
        error={skipError}
        watchNote={view.skipWatchNote}
      />
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  gradient: { position: 'absolute', top: 0, left: 0, right: 0 },
  topBar: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingHorizontal: 22,
    paddingTop: 12,
  },
  topLeft: { flexDirection: 'row', alignItems: 'center', gap: 14 },
  reloadBanner: { marginHorizontal: screenPadding.content, marginTop: 16 },
  titleBlock: { paddingHorizontal: 22, paddingTop: 22 },
  dateRow: { flexDirection: 'row', alignItems: 'center' },
  dateText: { letterSpacing: 0.4 },
  title: { marginTop: 8, marginBottom: 2 },
  skippedNote: { marginTop: 6 },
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
  actionWrap: { paddingHorizontal: 14, marginTop: 18 },
  divider: { height: 1, backgroundColor: colors.stroke, marginHorizontal: screenPadding.content, marginTop: 18 },
  descHead: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 9,
    paddingHorizontal: screenPadding.content,
    marginTop: 18,
  },
  blocks: { paddingHorizontal: screenPadding.content, marginTop: 10, gap: 10 },
});
