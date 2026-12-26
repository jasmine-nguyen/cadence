import React, { useCallback, useEffect, useMemo } from 'react';
import { View, StyleSheet } from 'react-native';
import { useIsFocused, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Text, Button, Columns, ScreenScroll, ServerLoadState, SERVER_ERROR, ErrorBanner } from '@/components';
import { CalendarPlus } from '@/components/icons';
import { type WeatherCondition } from '@/api/server';
import { TabHeader } from '@/features/TabHeader';
import { TodayHeader } from '@/features/today/TodayHeader';
import { PickedDay } from '@/features/today/PickedDay';
import { useWeekBrowse } from '@/features/today/useWeekBrowse';
import { useEaseOfferDismiss } from '@/features/today/useEaseOfferDismiss';
import { useFocusOrForegroundEffect } from '@/features/useFocusOrForegroundEffect';
import { usePolling } from '@/features/usePolling';
import {
  EaseOfferCard,
  PlannedWorkoutCard,
  CompletedWorkoutCard,
  ErrorWorkoutCard,
  NiceWorkCard,
  PlanCompleteCard,
  StrengthWorkoutCard,
} from '@/features/today/WorkoutCards';
import {
  WeekOverviewCard,
  PausedBanner,
  WhereYouLeftOff,
  RestNote,
  COROS_SYNC_ERROR,
  corosSyncBanner,
} from '@/features/today/TodayBlocks';
import { TodayView, todayViewFromReply, todayViewFromSeed } from '@/features/today/todayView';
import { TodayStateSwitcher } from '@/features/today/TodayStateSwitcher';
import { WatchGuidance } from '@/features/workout/WatchGuidance';
import { SkipSheet } from '@/features/workout/SkipSheet';
import { useStrengthActions } from '@/features/workout/useStrengthActions';
import { usePlanPause } from '@/features/usePlanPause';
import { useWeather } from '@/features/useWeather';
import { useStore } from '@/state/store';
import { watchSyncStatus } from '@/state/watchSync';
import { conditionIcon, weatherChip } from '@/state/weather';
import { seedGoalWorkout, seedGoalResult } from '@/state/data';
import { goalHeadline } from '@/state/journey';
import { centredColumn, colors, contentWidth, radius as radii, screenPadding } from '@/theme';

/**
 * Wide screen only: drops the side column so its first card (marginTop 14) lines up with main's
 * first card below the "Today's workout" header (~20 + 27 + 13); paused lines up its two banners.
 */
const SIDE_UNDER_HEADER = 47;
const SIDE_BESIDE_BANNER = 6;

/** Section header "Today's workout" + weather. */
function SectionHeader({ temp, condition = 'cloudy' }: { temp?: string; condition?: WeatherCondition }) {
  const Icon = conditionIcon(condition);
  return (
    <View style={styles.section}>
      <Text variant="h2">Today's workout</Text>
      {temp ? (
        <View style={styles.weather}>
          <Icon size={24} color={colors.textSecondary} strokeWidth={1.8} />
          <Text variant="cardTitle" weight="500" color="textSecondary">
            {temp}
          </Text>
        </View>
      ) : null}
    </View>
  );
}

/** Title bar for the empty and error states, like the other tabs. */
const simpleHeader = <TabHeader title="Today" />;

/** While a new plan's watch sync runs, Today checks again this often, so "sending" goes once it's done. */
const SENDING_RECHECK_MS = 30 * 1000;
const noop = () => {};

/**
 * The red COROS warning when the last watch sync (UTC ISO, null = never) is out of date; nothing when fresh. While
 * the server says a new plan's sync is still to come (`pending`), a calm "sending" line instead, re-checked by
 * `onRetry` every SENDING_RECHECK_MS while Today is on screen.
 */
function StaleSyncBanner({
  syncedAt,
  pending,
  onRetry,
}: {
  syncedAt: string | null;
  pending: boolean;
  onRetry: () => Promise<void>;
}) {
  const sync = watchSyncStatus(syncedAt, new Date(), pending);
  // Only while Today is on screen: a reload's failure is already Today's own error state, so no onError.
  const focused = useIsFocused();
  usePolling(sync.kind === 'sending' && focused, onRetry, noop, noop, SENDING_RECHECK_MS);
  if (sync.kind === 'fresh') return null;
  return (
    <View style={styles.bannerTop}>
      {sync.warning ? (
        <ErrorBanner {...corosSyncBanner(sync.label)} onRetry={onRetry} />
      ) : (
        <Text variant="bodySmall" color="textSecondary">
          {sync.label}
        </Text>
      )}
    </View>
  );
}

/** Today — the daily home. Renders every designed state. */
export default function Today() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const {
    todayState,
    today,
    todayLoadFailed,
    loadToday,
    setTodayState,
    journey,
    celebrationSeen,
    markCelebrationSeen,
    settings,
    setReplacePlan,
  } = useStore();
  const { resume, busy: resuming } = usePlanPause();
  // Skip and Mark done: once saved Today reloads and the strength card goes (skipped) or shows done.
  const strengthId = today && today.state !== 'empty' ? today.strength?.id : undefined;
  const strength = useStrengthActions(strengthId, () => void loadToday());
  const openStrength = () => {
    if (strengthId) router.push({ pathname: '/workout/strength', params: { id: strengthId } });
  };

  const easeDismiss = useEaseOfferDismiss(today);

  useFocusOrForegroundEffect(
    useCallback(() => {
      void loadToday();
    }, [loadToday]),
  );

  // Present Plan · Finished once when the plan is done; the card below reopens it.
  useEffect(() => {
    if (todayState !== 'finished' || celebrationSeen) return;
    markCelebrationSeen();
    router.push('/plan-complete');
  }, [todayState, celebrationSeen, markCelebrationSeen, router]);

  const bodyPad = { paddingBottom: 130 + insets.bottom };

  // Real data when the chosen state is the server's (or its load failed). Otherwise the dev
  // switcher is previewing a state the data doesn't have, so the seed data renders.
  const real = (todayState === 'error' && todayLoadFailed) || (today !== null && todayState === today.state);
  const hasPlan = today !== null && today.state !== 'empty';
  // Only today's real, still-planned run gets a forecast; the seed preview shows no chip.
  const weather = useWeather(
    real && today?.state === 'planned' && today.workout?.status === 'planned' ? today.workout.date : null,
  );
  const view: TodayView = useMemo(
    () => (real && hasPlan ? todayViewFromReply(today, settings.units) : todayViewFromSeed(todayState)),
    [real, hasPlan, today, settings.units, todayState],
  );
  const { browse, day, backToToday } = useWeekBrowse(
    view,
    settings.units,
    real && (todayState === 'planned' || todayState === 'completed'),
  );
  // The real run opens by its id; the seed preview opens the sample run.
  const workoutId = view.workout?.id;
  const openWorkout = () =>
    router.push(workoutId ? { pathname: '/workout', params: { id: workoutId } } : '/workout');
  const openPlanWeek = (week: number) => router.navigate({ pathname: '/plan', params: { week: String(week) } });
  // The header's week label opens the week she swiped to; the week card always opens this week.
  const openShownWeek = () => openPlanWeek(browse?.weeks[browse.index].number ?? view.weekNumber);
  // Both choices (`EaseAction`) open Plan, which asks to hold or opens its Intensity sheet.
  const easeOffer = view.easeOffer && !easeDismiss.hidden ? (
    <EaseOfferCard
      onEase={(ease) => router.navigate({ pathname: '/plan', params: { ease } })}
      onDismiss={easeDismiss.dismiss}
      busy={easeDismiss.busy}
    />
  ) : null;
  // A real error with no earlier reply knows no run.
  const errorWorkout = real && !hasPlan ? null : view.workout;
  // Only a real reply with a plan knows the last watch sync; the seed preview never warns.
  const staleSync =
    real && hasPlan ? (
      <StaleSyncBanner
        syncedAt={today.corosSyncedAt ?? null}
        pending={today.watchSyncPending ?? false}
        onRetry={loadToday}
      />
    ) : null;

  // Below the week strip: the day she tapped in it, else today's cards.
  const body = (cards: React.ReactNode) =>
    day ? (
      <PickedDay day={day} bottomPadding={bodyPad.paddingBottom} onBack={backToToday} />
    ) : (
      <ScreenScroll contentContainerStyle={[styles.body, bodyPad]}>
        {staleSync}
        {cards}
      </ScreenScroll>
    );

  if (today === null && !todayLoadFailed) {
    return (
      <View style={styles.root}>
        <ServerLoadState state="loading" />
      </View>
    );
  }

  let content: React.ReactNode;

  switch (todayState) {
    case 'planned':
      content = (
        <>
          <TodayHeader
            variant="planned"
            week={view.strip}
            weekLabel={view.weekLabel}
            progress={view.progress}
            badge={view.checkInDue}
            onOpenWeek={openShownWeek}
            browse={browse}
            onBell={() => router.push('/checkin')}
          />
          {body(
            <Columns
              sideOffset={SIDE_UNDER_HEADER}
              main={
                <>
                  <SectionHeader temp={weather ? weatherChip(weather) : undefined} condition={weather?.condition} />
                  {view.workout ? (
                    <>
                      <PlannedWorkoutCard workout={view.workout} onOpen={openWorkout} />
                      {view.workout.missed ? null : <WatchGuidance style={styles.watchHint} />}
                    </>
                  ) : view.strength ? null : (
                    <RestNote message={'Rest day — no run today.\nRecovery is part of training.'} />
                  )}
                  {view.strength ? (
                    <StrengthWorkoutCard
                      strength={view.strength}
                      busy={strength.busy}
                      onOpen={openStrength}
                      onSkip={strength.skip.show}
                      onMarkDone={strength.markDone}
                    />
                  ) : null}
                  {easeOffer}
                </>
              }
              side={
                <WeekOverviewCard
                  week={view.weekNumber}
                  progress={view.overview}
                  goalLabel={view.goalLabel}
                  onOpen={() => openPlanWeek(view.weekNumber)}
                />
              }
            />,
          )}
        </>
      );
      break;

    case 'paused':
      content = (
        <>
          <TodayHeader
            variant="paused"
            week={view.strip}
            onBell={() => router.push('/checkin')}
          />
          <ScreenScroll contentContainerStyle={[styles.body, bodyPad]}>
            {staleSync}
            <Columns
              sideOffset={SIDE_BESIDE_BANNER}
              main={
                view.paused ? (
                  // The seed preview resumes on the phone only.
                  <PausedBanner
                    pausedAt={view.paused.pausedOn}
                    onResume={real ? resume : () => setTodayState('planned')}
                    busy={resuming}
                  />
                ) : null
              }
              side={
                <>
                  {view.paused ? (
                    <WhereYouLeftOff
                      week={view.paused.week}
                      totalWeeks={view.paused.totalWeeks}
                      progress={view.paused}
                      goalLabel={view.goalLabel}
                    />
                  ) : null}
                  <RestNote />
                </>
              }
            />
          </ScreenScroll>
        </>
      );
      break;

    case 'completed':
      content = (
        <>
          <TodayHeader
            variant="completed"
            week={view.strip}
            weekLabel={view.weekLabel}
            progress={view.progress}
            onOpenWeek={openShownWeek}
            browse={browse}
          />
          {body(
            <Columns
              sideOffset={SIDE_UNDER_HEADER}
              main={
                <>
                  <View style={styles.sectionOnly}>
                    <Text variant="h2">Today's workout</Text>
                  </View>
                  {view.workout && view.result ? (
                    <CompletedWorkoutCard workout={view.workout} result={view.result} />
                  ) : null}
                  {easeOffer}
                </>
              }
              side={
                <>
                  <NiceWorkCard
                    briefing={view.briefing}
                    // Asked once: after that her rating is changed from Summary (the run's Activity page).
                    onFeedback={
                      view.rated
                        ? undefined
                        : () =>
                            // The real run's id saves the rating; without one (a seeded preview) nothing is saved.
                            real && today?.state === 'completed'
                              ? router.push({ pathname: '/feedback', params: { workoutId: today.workout.id } })
                              : router.push('/feedback')
                    }
                    // Only a real done run has an Activity page (same id); the seeded preview shows no Summary.
                    onSummary={
                      real && today?.state === 'completed'
                        ? () => router.push(`/activity/${today.workout.id}`)
                        : undefined
                    }
                  />
                  <WeekOverviewCard
                    week={view.weekNumber}
                    progress={view.overview}
                    goalLabel={view.goalLabel}
                  />
                </>
              }
            />,
          )}
        </>
      );
      break;

    case 'finished':
      content = (
        <>
          <TodayHeader
            variant="completed"
            week={view.strip}
            weekLabel={view.weekLabel}
            progress={view.progress}
            onOpenWeek={openShownWeek}
          />
          <ScreenScroll contentContainerStyle={[styles.body, bodyPad]}>
            <Columns
              sideOffset={SIDE_UNDER_HEADER}
              main={
                <>
                  <View style={styles.sectionOnly}>
                    <Text variant="h2">Today's workout</Text>
                  </View>
                  <CompletedWorkoutCard workout={seedGoalWorkout} result={seedGoalResult} />
                </>
              }
              side={
                <PlanCompleteCard
                  copy={`${goalHeadline(journey)} That's the whole plan — ${journey.sessionsCompleted} sessions done.`}
                  onOpen={() => router.push('/plan-complete')}
                />
              }
            />
          </ScreenScroll>
        </>
      );
      break;

    case 'empty':
      content = (
        <>
          {simpleHeader}
          <View style={styles.emptyWrap}>
            <View style={styles.emptyTile}>
              <CalendarPlus size={46} color={colors.accentCyan} strokeWidth={1.6} />
            </View>
            <Text variant="h1" center style={styles.emptyTitle}>
              No plan yet
            </Text>
            <Text variant="body" color="textSecondary" center style={styles.emptyCopy}>
              Tell us your goal and we'll build a walk-run plan that fits your week.
            </Text>
            <Button
              label="Create your plan"
              full={false}
              onPress={() => {
                setReplacePlan(false);
                router.push('/onboarding');
              }}
              style={styles.emptyCta}
            />
          </View>
        </>
      );
      break;

    case 'error':
      content = (
        <>
          {simpleHeader}
          <ScreenScroll contentContainerStyle={[styles.body, styles.bannerTop, bodyPad]}>
            <ErrorBanner {...(real ? SERVER_ERROR : COROS_SYNC_ERROR)} onRetry={loadToday} />
            <Columns
              main={
                <>
                  <View style={styles.sectionOnly}>
                    <Text variant="h2">Today's workout</Text>
                  </View>
                  <ErrorWorkoutCard workout={errorWorkout} />
                </>
              }
              side={null}
            />
          </ScreenScroll>
        </>
      );
      break;
  }

  return (
    <View style={styles.root}>
      {content}
      <SkipSheet skip={strength.skip} />
      {__DEV__ && <TodayStateSwitcher />}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  body: { paddingHorizontal: screenPadding.content },
  bannerTop: { paddingTop: 20 },
  section: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginTop: 20,
    marginBottom: 13,
  },
  sectionOnly: { marginTop: 22, marginBottom: 13 },
  weather: { flexDirection: 'row', alignItems: 'center', gap: 7 },
  watchHint: { marginTop: 14 },
  emptyWrap: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 40,
    ...centredColumn(contentWidth.form),
  },
  emptyTile: {
    width: 96,
    height: 96,
    borderRadius: 28,
    backgroundColor: colors.cardInset,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 26,
  },
  emptyTitle: { fontSize: 24, marginBottom: 12 },
  emptyCopy: { marginBottom: 30 },
  emptyCta: { paddingHorizontal: 40 },
});
