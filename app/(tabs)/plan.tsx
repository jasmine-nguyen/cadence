import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  AppState,
  View,
  Pressable,
  Alert,
  Animated,
  PanResponder,
  ScrollView,
  StyleSheet,
  LayoutChangeEvent,
  NativeScrollEvent,
  NativeSyntheticEvent,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useFocusEffect, useLocalSearchParams, useRouter } from 'expo-router';
import {
  Text,
  Button,
  ScreenScroll,
  StatTile,
  Chip,
  ServerLoadState,
  ErrorBanner,
  SERVER_ERROR,
  useHeaderTopPadding,
  useTopRightClearance,
  useWideScreen,
} from '@/components';
import { Pause } from '@/components/icons';
import { fetchPlan, markStrengthDone } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { reloadFailed, serverLoadState } from '@/api/serverLoadState';
import { AddRunSheet } from '@/features/plan/AddRunSheet';
import { DayRow } from '@/features/plan/DayRow';
import { MultiWeek } from '@/features/plan/MultiWeek';
import { StrengthSheet } from '@/features/plan/StrengthSheet';
import type { EaseAction } from '@/features/plan/easeAction';
import { PlanPaceSheet } from '@/features/plan/PlanPaceSheet';
import { useHoldWeek } from '@/features/plan/useHoldWeek';
import { usePaceChange } from '@/features/plan/usePaceChange';
import { useRunMove } from '@/features/plan/useRunMove';
import { useStrengthDays } from '@/features/plan/useStrengthDays';
import { dayTap } from '@/features/plan/dayTap';
import { DragEvent, DragOutcome, DragSession, isDragging, stepDrag } from '@/features/plan/dragSession';
import { draggable, dropMove, onHoldDays, PlanView, toPlanView, weekTabIndex } from '@/features/plan/planView';
import { PausePlanSheet } from '@/features/PausePlanSheet';
import { usePlanPause } from '@/features/usePlanPause';
import { useServerChange } from '@/features/useServerChange';
import { useTransientNote } from '@/features/useTransientNote';
import { useStore } from '@/state/store';
import { PlanDay } from '@/state/types';
import { planPaceLine } from '@/state/planProgression';
import { centredColumn, colors, contentWidth, radius as radii, screenPadding, alpha } from '@/theme';

const CARD_HEIGHT = 58;
const LONG_PRESS_MS = 240;
// A dragged card this close (pt) to the top or bottom of the visible list scrolls it, EDGE_STEP pt a tick.
const EDGE_PX = 56;
const EDGE_STEP = 6;
const EDGE_TICK_MS = 16;
const ALL_WEEKS = -1;

/** Plan / Calendar — week view · multi-week · reschedule · paused, from the server's plan. */
export default function Plan() {
  const insets = useSafeAreaInsets();
  const headerTop = useHeaderTopPadding(8);
  const clearance = useTopRightClearance();
  const wide = useWideScreen();
  const { settings, setReplacePlan } = useStore();
  const result = useServerData(fetchPlan);
  const { pause, resume, busy } = usePlanPause(result.reload);
  const { data } = result;
  const state = serverLoadState(result, (d) => 'state' in d);
  const plan = data && !('state' in data) ? data : null;
  const view = useMemo(() => (plan ? toPlanView(plan, settings.units) : null), [plan, settings.units]);
  const paused = !!view && view.paused;
  const onReloadFailed = reloadFailed(result) ? result.reload : undefined;
  // One note for the header's changes: the newest one's note wins.
  const [headerNote, setHeaderNote] = useTransientNote();
  const strengthDays = useStrengthDays(result.reload, setHeaderNote);
  const holdWeek = useHoldWeek(result.reload, setHeaderNote);
  const pace = usePaceChange(result.reload, setHeaderNote);
  // The week list sets it: ends a drag left showing.
  const endDragRef = useRef<() => void>(() => {});

  // A week index or ALL_WEEKS; null opens on the week holding today.
  const [tab, setTab] = useState<number | null>(null);
  const [pauseOpen, setPauseOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const [strengthOpen, setStrengthOpen] = useState(false);
  const [paceOpen, setPaceOpen] = useState(false);
  const router = useRouter();
  // The run page (a plan run, or one she added); a done plan run opens what she ran, as Today does.
  const openWorkout = (id: string) => router.push({ pathname: '/workout', params: { id } });
  const openActivity = (id: string) => router.push(`/activity/${id}`);

  // Today's week card opens Plan on its week (`week` = the plan week number). The param is
  // cleared once used, so tapping it again works and a week chosen here isn't overridden.
  const { week, ease } = useLocalSearchParams<{ week?: string; ease?: EaseAction }>();
  useEffect(() => {
    if (!week || !view) return;
    setTab(weekTabIndex(view.weeks, Number(week))); // null: the week holding today
    router.setParams({ week: undefined });
  }, [week, view, router]);

  // Today's ease card opens Plan with `ease`: once the plan has loaded, ask to hold or open the pace sheet (only on
  // an active plan), then clear it so it acts once.
  useEffect(() => {
    if (!ease || !data) return;
    if (plan && !paused) {
      if (ease === 'hold') holdWeek.confirm();
      else setPaceOpen(true);
    }
    router.setParams({ ease: undefined });
  }, [ease, data, plan, paused, router]); // not holdWeek: rebuilt each render, and `ease` gates it

  const selected = !view
    ? 0
    : tab === ALL_WEEKS
      ? ALL_WEEKS
      : Math.min(tab ?? view.currentWeekIndex, view.weeks.length - 1);

  let body: React.ReactNode;
  if (state !== 'ready' || !view) {
    // `view` is set whenever the state is ready; the `!view` check only narrows its type.
    body = (
      <ServerLoadState
        state={state === 'ready' ? 'empty' : state}
        onRetry={result.reload}
        empty={{
          title: 'No plan yet',
          message: 'Your weeks show up here once your plan is made.',
          titleVariant: 'h2',
        }}
      />
    );
  } else if (paused) {
    body = (
      <PausedPlan
        view={view}
        onResume={resume}
        busy={busy}
        onReloadFailed={onReloadFailed}
        onOpenAdded={openWorkout}
      />
    );
  } else {
    body = (
      <>
        {onReloadFailed ? (
          <View style={styles.pageColumn}>
            <ErrorBanner {...SERVER_ERROR} onRetry={onReloadFailed} style={styles.weekReloadBanner} />
          </View>
        ) : null}
        {pace.adjusting || headerNote ? (
          <Text variant="meta" color="textSecondary" style={[styles.body, styles.pageColumn, styles.watchNote]}>
            {pace.adjusting ? 'Your coach is adjusting your plan…' : headerNote}
          </Text>
        ) : null}
        <View style={styles.tabsRow}>
          <ScreenScroll horizontal contentContainerStyle={styles.tabs}>
            {view.weeks.map((w, i) => (
              <Chip
                key={w.index}
                label={`Week ${w.index}`}
                selected={selected === i}
                onPress={() => setTab(i)}
                style={styles.weekChip}
              />
            ))}
            <Chip
              label="All weeks"
              selected={selected === ALL_WEEKS}
              onPress={() => setTab(ALL_WEEKS)}
              style={styles.weekChip}
            />
          </ScreenScroll>
        </View>

        {selected === ALL_WEEKS ? (
          <ScreenScroll contentContainerStyle={[styles.body, styles.pageColumn, { paddingBottom: 100 + insets.bottom }]}>
            <MultiWeek weeks={view.weeks} sessionsTotal={view.tiles.sessions.total} />
          </ScreenScroll>
        ) : (
          // Keyed by week so the drag gesture starts fresh on each week's days.
          <ReschedulableWeek
            key={selected}
            days={view.weeks[selected].days}
            earliestChangeDate={view.earliestChangeDate}
            onChanged={result.reload}
            onOpenWorkout={openWorkout}
            onOpenActivity={openActivity}
            endDragRef={endDragRef}
            footer={<Button label="Add a run" variant="outline" onPress={() => setAddOpen(true)} style={styles.addBtn} />}
          />
        )}
      </>
    );
  }

  return (
    <View
      style={styles.root}
      // Any new touch on Plan ends a drag left showing, then goes on as usual (a drag's own touch began earlier).
      onStartShouldSetResponderCapture={() => {
        endDragRef.current();
        return false;
      }}
    >
      {/* Wide: the goal and the stats share one row to save height. Styles switch, the tree doesn't. */}
      <View style={[styles.header, { paddingTop: headerTop }, wide && styles.headerWide]}>
        <View style={[styles.headerRow, clearance, wide && styles.headerRowWide]}>
          <View style={styles.headerText}>
            <Text variant="overline" color="textMuted" style={styles.overline}>
              Your plan
            </Text>
            {view ? (
              <Text variant="h2" style={styles.goal}>
                {view.goalTitle}
              </Text>
            ) : null}
            {view?.goalLabel ? (
              <Text variant="bodySmall" color="textSecondary">
                {view.goalLabel}
                {view.pastTarget ? ' · your runs now go past this date' : ''}
              </Text>
            ) : null}
            {plan ? (
              <Text variant="bodySmall" color="textSecondary">
                {planPaceLine(plan.progression, plan.maxRunMin)}
              </Text>
            ) : null}
          </View>
          <View style={styles.pills}>
            {view ? (
              <HeaderPill
                label={paused ? 'Paused' : 'Pause'}
                icon={<Pause size={13} color={colors.gold} fill={colors.gold} strokeWidth={0} />}
                on={paused}
                disabled={paused}
                onPress={() => setPauseOpen(true)}
              />
            ) : null}
            {plan && !paused ? (
              <>
                <HeaderPill
                  label="Pace"
                  disabled={pace.busy}
                  onPress={() => setPaceOpen(true)}
                />
                <HeaderPill
                  label={`Strength · ${plan.strengthDaysPerWeek} · ${plan.strengthSessionMinutes} min`}
                  disabled={strengthDays.busy}
                  onPress={() => setStrengthOpen(true)}
                />
                <HeaderPill
                  label="This is too much"
                  disabled={holdWeek.busy}
                  onPress={holdWeek.confirm}
                />
              </>
            ) : null}
            {view ? (
              <HeaderPill
                label="New plan"
                muted
                disabled={false}
                onPress={() =>
                  // The server keeps or deletes the old plan at the save, so one message covers both.
                  Alert.alert(
                    'Start a new plan?',
                    "Your current plan ends once the new one is built. If you've done any session in it, it stays in your history; if not, it's deleted. Your done runs stay.",
                    [
                      { text: 'Cancel', style: 'cancel' },
                      {
                        text: 'Start a new plan',
                        onPress: () => {
                          setReplacePlan(true);
                          router.push('/onboarding');
                        },
                      },
                    ],
                  )
                }
              />
            ) : null}
          </View>
        </View>

        {view && !paused && (
          <View style={[styles.stats, clearance, wide && styles.statsWide]}>
            <StatTile card value={`${view.tiles.weeks.done}`} suffix={`/${view.tiles.weeks.total}`} label="Weeks" />
            <StatTile
              card
              value={`${view.tiles.sessions.done}`}
              suffix={`/${view.tiles.sessions.total}`}
              label="Sessions"
            />
            <StatTile
              card
              value={`${view.tiles.minutes.done}`}
              suffix={`/${view.tiles.minutes.total} min`}
              label="Time"
            />
          </View>
        )}
      </View>

      {body}

      {data && !('state' in data) ? (
        <AddRunSheet
          visible={addOpen}
          onDismiss={() => setAddOpen(false)}
          earliestChangeDate={data.earliestChangeDate}
          today={data.today}
          firstPlanDay={data.firstPlanDay}
          lastPlanDay={data.lastPlanDay}
          units={settings.units}
          onChanged={result.reload}
        />
      ) : null}

      {plan ? (
        <>
          <StrengthSheet
            visible={strengthOpen}
            runDays={plan.runDaysPerWeek}
            strengthDays={plan.strengthDaysPerWeek}
            sessionMinutes={plan.strengthSessionMinutes}
            onDismiss={() => setStrengthOpen(false)}
            onSave={(count, minutes) => void strengthDays.change(count, minutes)}
          />
          <PlanPaceSheet
            visible={paceOpen}
            progression={plan.progression}
            maxRunMin={plan.maxRunMin}
            onDismiss={() => setPaceOpen(false)}
            onSave={(progression, maxRunMin) => void pace.change(progression, maxRunMin)}
          />
        </>
      ) : null}

      <PausePlanSheet
        visible={pauseOpen}
        onDismiss={() => setPauseOpen(false)}
        busy={busy}
        onConfirm={(d) => {
          setPauseOpen(false);
          void pause(d);
        }}
      />
    </View>
  );
}

/**
 * A gold pill in the Plan header (Pause, pace, Strength days): filled while `on`. `muted`: grey text and border
 * (New plan), same shape and size, for a less everyday action.
 */
function HeaderPill({
  label,
  icon,
  on = false,
  muted = false,
  disabled,
  onPress,
}: {
  label: string;
  icon?: React.ReactNode;
  on?: boolean;
  muted?: boolean;
  disabled: boolean;
  onPress: () => void;
}) {
  return (
    <Pressable
      disabled={disabled}
      onPress={onPress}
      accessibilityRole="button"
      accessibilityState={{ disabled }}
      style={[styles.pill, muted ? styles.pillMuted : on ? styles.pillOn : styles.pillOff]}
    >
      {icon}
      <Text variant="meta" weight="600" color={muted ? 'textSecondary' : 'gold'}>
        {label}
      </Text>
    </Pressable>
  );
}

/** Paused Plan — banner + dimmed weeks + the current week's sessions on hold. */
function PausedPlan({
  view,
  onResume,
  busy,
  onReloadFailed,
  onOpenAdded,
}: {
  view: PlanView;
  onResume: () => void;
  busy: boolean;
  /** A tap on a run she added opens it (its page can skip it). */
  onOpenAdded: (id: string) => void;
  /** Set when the latest reload failed: shows the server warning with Try again above the stale plan. */
  onReloadFailed?: () => void;
}) {
  const insets = useSafeAreaInsets();
  const onHold = onHoldDays(view.weeks[view.currentWeekIndex].days);
  return (
    <ScreenScroll contentContainerStyle={[styles.body, styles.pageColumn, { paddingBottom: 100 + insets.bottom }]}>
      {onReloadFailed ? (
        <ErrorBanner {...SERVER_ERROR} onRetry={onReloadFailed} style={styles.reloadBanner} />
      ) : null}
      <View style={styles.pausedBanner}>
        <View style={styles.pausedHead}>
          <Pause size={20} color={colors.gold} fill={colors.gold} strokeWidth={0} />
          <Text variant="cardTitle" weight="700" style={styles.pausedTitle}>
            Plan paused
          </Text>
        </View>
        <Text variant="bodySmall" color="textSecondary" style={styles.pausedCopy}>
          {view.pausedOnLabel ? `Paused on ${view.pausedOnLabel}. ` : ''}Your {view.weeks.length}-week plan is
          frozen — resume any time and the remaining weeks shift forward from that day.
        </Text>
        <Button label="Resume plan" onPress={onResume} loading={busy} style={styles.resumeBtn} />
      </View>

      <View style={styles.pausedTabs}>
        {view.weeks.map((w, i) => (
          <Chip
            key={w.index}
            label={`Week ${w.index}`}
            selected={i === view.currentWeekIndex}
            selectedColor={colors.stroke}
            style={styles.weekChip}
          />
        ))}
      </View>

      <View style={styles.onHold}>
        {onHold.map((d) => (
          <PausedRow key={d.date} weekday={d.weekday} date={d.date} text={`${d.title} · on hold`} />
        ))}
      </View>

      {view.addedRunsAhead.length ? (
        <View style={styles.addedRuns}>
          <Text variant="overline" color="textMuted">
            Runs you added · still on your watch
          </Text>
          {view.addedRunsAhead.map((r) => (
            <PausedRow
              key={r.id}
              weekday={r.weekday}
              date={r.date}
              text={`${r.title} · ${r.meta}`}
              onPress={() => onOpenAdded(r.id)}
            />
          ))}
        </View>
      ) : null}
    </ScreenScroll>
  );
}

/** A paused Plan row: the day, then its run; `onPress` opens it. */
function PausedRow({ weekday, date, text, onPress }: { weekday: string; date: number; text: string; onPress?: () => void }) {
  return (
    <Pressable style={styles.onHoldRow} onPress={onPress} disabled={!onPress} accessibilityRole={onPress ? 'button' : undefined}>
      <View style={styles.dayCol}>
        <Text variant="overline" weight="700" color="textMuted" style={styles.onHoldWeekday}>
          {weekday}
        </Text>
        <Text variant="cardTitle" weight="700" color="textSecondary">
          {date}
        </Text>
      </View>
      <View style={styles.onHoldCard}>
        <Text variant="bodySmall" weight="600" color="textSecondary">
          {text}
        </Text>
      </View>
    </Pressable>
  );
}

/** The days with the cards in rows `a` and `b` traded; each row keeps its date. */
function swapCards(days: PlanDay[], a: number, b: number): PlanDay[] {
  const card = (from: PlanDay, row: PlanDay) => ({ ...from, weekday: row.weekday, date: row.date, isoDate: row.isoDate });
  return days.map((d, i) => (i === a ? card(days[b], d) : i === b ? card(days[a], d) : d));
}

/**
 * Week view with long-press drag-to-reschedule. Long-press a session, drag it
 * over another day, release to move it there (swapping with a run already on it).
 * The server saves it and refuses a move that breaks the week's rules.
 */
function ReschedulableWeek({
  days: serverDays,
  earliestChangeDate,
  onChanged,
  onOpenWorkout,
  onOpenActivity,
  endDragRef,
  footer,
}: {
  days: PlanDay[];
  earliestChangeDate: string;
  /** Reloads the plan from the server. */
  onChanged: () => void;
  /** A tap opens a run's page (a plan run, or one she added): `dayTap` chooses. */
  onOpenWorkout: (id: string) => void;
  /** A tap on a done plan run opens its activity page. */
  onOpenActivity: (id: string) => void;
  /** Set here to end a drag left showing; the screen calls it on any new touch. */
  endDragRef: React.MutableRefObject<() => void>;
  /** Below the days, outside the drag gesture so its taps get through. */
  footer: React.ReactNode;
}) {
  const insets = useSafeAreaInsets();
  const [days, setDays] = useState<PlanDay[]>(serverDays);
  const [note, setNote] = useTransientNote();

  // Re-seed when a new reply arrives (after a move, or a reload).
  const seededFrom = useRef(serverDays);
  if (seededFrom.current !== serverDays) {
    seededFrom.current = serverDays;
    setDays(serverDays);
  }

  // The pan handlers are made once, so they read the latest values through refs.
  const daysRef = useRef(days);
  daysRef.current = days;
  const earliestRef = useRef(earliestChangeDate);
  earliestRef.current = earliestChangeDate;
  const onOpenWorkoutRef = useRef(onOpenWorkout);
  onOpenWorkoutRef.current = onOpenWorkout;
  const onOpenActivityRef = useRef(onOpenActivity);
  onOpenActivityRef.current = onOpenActivity;
  // Saved as done → Today and the plan reload, and the day shows done.
  const { run: runMarkDone, busy: markingDone } = useServerChange(onChanged);
  const askMarkDone = (day: PlanDay) => {
    const id = day.strength?.markDoneId;
    if (!id || markingDone) return; // the row is disabled while a Mark done saves
    Alert.alert(`Mark ${day.strength?.title} done?`, undefined, [
      { text: 'Cancel', style: 'cancel' },
      {
        text: 'Mark done',
        onPress: () =>
          void runMarkDone(
            async () => {
              await markStrengthDone(id);
            },
            "This strength day can't be marked done any more.",
            "Couldn't mark it done. Try again.",
          ),
      },
    ]);
  };
  const askMarkDoneRef = useRef(askMarkDone);
  askMarkDoneRef.current = askMarkDone;
  const busyRef = useRef(false); // a move is saving: ignore new drags

  const moveRun = useRunMove(onChanged);
  const saveMove = async (from: number, to: number, move: { workoutId: string; date: string }) => {
    busyRef.current = true;
    const before = daysRef.current;
    setDays(swapCards(before, from, to));
    try {
      const note = await moveRun(move.workoutId, move.date, () => setDays(before));
      if (note) setNote(note);
    } finally {
      busyRef.current = false;
    }
  };
  const saveMoveRef = useRef(saveMove);
  saveMoveRef.current = saveMove;

  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [targetIndex, setTargetIndex] = useState<number | null>(null);
  const floatY = useRef(new Animated.Value(0)).current;

  const rowLayouts = useRef<{ y: number; h: number }[]>([]);
  // The list's top on screen: kept in step with the scroll, measured again when a drag starts.
  const listPageY = useRef(0);
  const listRef = useRef<React.ComponentRef<typeof View>>(null);
  const wrapRef = useRef<React.ComponentRef<typeof View>>(null);
  const scrollRef = useRef<React.ComponentRef<typeof ScrollView>>(null);
  // The touch's phase (pressing or dragging) and what a release means: `dragSession`.
  const sessionRef = useRef<DragSession>({ phase: 'idle' });
  const longPressTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const lastPageY = useRef(0);
  // Tags each touch: a long press still measuring only starts a drag for its own touch.
  const nextTouch = useRef(0);

  // The scroll: offset, visible height and content height, plus the scroll view's and the card's
  // frame on screen (for the edge auto-scroll and the floating card), measured when a drag starts.
  const scrollY = useRef(0);
  const viewportH = useRef(0);
  const contentH = useRef(0);
  const viewTop = useRef(0);
  const viewBottom = useRef(0);
  const wrapPageY = useRef(0);
  const hintH = useRef(0);
  const autoScroll = useRef<ReturnType<typeof setInterval> | null>(null);
  const autoDir = useRef(0);

  const onListLayout = () => {
    listRef.current?.measureInWindow((_x, y) => {
      listPageY.current = y;
    });
  };

  const onScroll = (e: NativeSyntheticEvent<NativeScrollEvent>) => {
    const y = e.nativeEvent.contentOffset.y;
    listPageY.current -= y - scrollY.current;
    scrollY.current = y;
  };

  /** Top and height of a view on screen; null when it isn't mounted. */
  const frameOnScreen = (view: Pick<React.ComponentRef<typeof View>, 'measureInWindow'> | null) =>
    new Promise<{ y: number; h: number } | null>((resolve) => {
      if (!view) resolve(null);
      else view.measureInWindow((_x, y, _w, h) => resolve({ y, h }));
    });

  const indexAtPageY = (pageY: number) => {
    const rel = pageY - listPageY.current;
    for (let i = 0; i < rowLayouts.current.length; i++) {
      const r = rowLayouts.current[i];
      if (r && rel >= r.y && rel <= r.y + r.h) return i;
    }
    return rel < 0 ? 0 : daysRef.current.length - 1;
  };

  const clearTimer = () => {
    if (longPressTimer.current) {
      clearTimeout(longPressTimer.current);
      longPressTimer.current = null;
    }
  };

  const stopAutoScroll = () => {
    if (autoScroll.current) clearInterval(autoScroll.current);
    autoScroll.current = null;
    autoDir.current = 0;
  };
  /** Steps the drag's state and shows it; leaving a drag stops its timer and auto-scroll. */
  const apply = (event: DragEvent): DragOutcome => {
    const { state, outcome } = stepDrag(sessionRef.current, event);
    sessionRef.current = state;
    // React skips a render when a value is unchanged.
    setDragIndex(isDragging(state) ? state.from : null);
    setTargetIndex(isDragging(state) ? state.target : null);
    // A long press that can no longer start (moved past the slop, ended) stops waiting.
    if (state.phase === 'idle' || (state.phase === 'pressing' && !state.canDrag)) clearTimer();
    if (!isDragging(state)) stopAutoScroll();
    return outcome;
  };

  /** Ends any touch in progress, saving nothing (a long press still waiting included). */
  // It reads refs and stable setters only, so the first render's copy (in the pan responder and hooks) does.
  const reset = () => {
    apply({ type: 'end' });
  };
  // A new touch anywhere on Plan ends a drag left showing (its release was lost).
  endDragRef.current = () => {
    if (isDragging(sessionRef.current)) reset();
  };
  // Leaving the tab (or the week, which unmounts it) or the app leaving the front ends the touch, whatever it was
  // doing: no timer outlives it.
  useFocusEffect(useCallback(() => () => reset(), [])); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const sub = AppState.addEventListener('change', (s) => {
      if (s !== 'active') reset();
    });
    return () => sub.remove();
  }, []);

  /** The floating card follows the finger; the row under it is the drop target. */
  const followFinger = (pageY: number) => {
    floatY.setValue(pageY - wrapPageY.current - CARD_HEIGHT / 2);
    apply({ type: 'moved', pageY, index: indexAtPageY(pageY) });
  };

  /** While a dragged card is held near the top or bottom of the visible list, scroll that way. */
  const edgeScroll = (pageY: number) => {
    const bottom = viewBottom.current - hintH.current; // the hint bar covers the list's bottom while dragging
    autoDir.current = pageY < viewTop.current + EDGE_PX ? -1 : pageY > bottom - EDGE_PX ? 1 : 0;
    if (autoDir.current === 0) return stopAutoScroll();
    if (autoScroll.current) return;
    autoScroll.current = setInterval(() => {
      const max = Math.max(0, contentH.current - viewportH.current);
      const next = Math.max(0, Math.min(max, scrollY.current + autoDir.current * EDGE_STEP));
      if (next === scrollY.current) return;
      // Moved here, not in onScroll: the scroll event then sees no change, so it isn't counted twice.
      listPageY.current -= next - scrollY.current;
      scrollY.current = next;
      // Works while user scrolling is off: that only stops her finger scrolling it.
      scrollRef.current?.scrollTo({ y: next, animated: false });
      followFinger(lastPageY.current);
    }, EDGE_TICK_MS);
  };

  const pan = useRef(
    PanResponder.create({
      // Bubble, not capture: the scroll view can take a swipe until the long press fires.
      onStartShouldSetPanResponder: () => true,
      // Before the long press a swipe is the page's scroll; once dragging, the drag keeps the touch.
      onPanResponderTerminationRequest: () => !isDragging(sessionRef.current),
      onPanResponderGrant: (e) => {
        clearTimer();
        nextTouch.current += 1;
        const touch = nextTouch.current;
        const pageY = e.nativeEvent.pageY;
        lastPageY.current = pageY;
        const idx = indexAtPageY(pageY);
        const canDrag = !busyRef.current && draggable(daysRef.current[idx]);
        apply({ type: 'press', touch, pageY, index: idx, canDrag });
        if (canDrag) {
          longPressTimer.current = setTimeout(() => {
            longPressTimer.current = null;
            // The list moved with the scroll: measure everything again before the drag starts.
            void Promise.all([
              frameOnScreen(listRef.current),
              frameOnScreen(scrollRef.current),
              frameOnScreen(wrapRef.current),
            ]).then(([list, scroll, wrap]) => {
              if (!list || !scroll || !wrap) return;
              // Harmless if no drag starts (the touch ended, moved or was taken while measuring): `stepDrag` decides.
              listPageY.current = list.y;
              viewTop.current = scroll.y;
              viewBottom.current = scroll.y + scroll.h;
              wrapPageY.current = wrap.y;
              floatY.setValue(lastPageY.current - wrap.y - CARD_HEIGHT / 2);
              apply({ type: 'longPressReady', touch });
            });
          }, LONG_PRESS_MS);
        }
      },
      onPanResponderMove: (e) => {
        const pageY = e.nativeEvent.pageY;
        lastPageY.current = pageY;
        if (!isDragging(sessionRef.current)) {
          // Not yet dragging: a real drag/scroll cancels the pending long-press.
          apply({ type: 'moved', pageY, index: indexAtPageY(pageY) });
          return;
        }
        followFinger(pageY);
        edgeScroll(pageY);
      },
      onPanResponderRelease: (e) => {
        const pageY = e.nativeEvent.pageY;
        // Back to idle first, so nothing thrown below can leave the drag showing.
        const outcome = apply({ type: 'release', pageY, index: indexAtPageY(pageY) });
        if (outcome?.kind === 'tap') {
          const tapped = daysRef.current[outcome.index];
          const tap = dayTap(tapped);
          if (tap?.kind === 'added' || tap?.kind === 'run') onOpenWorkoutRef.current(tap.id);
          else if (tap?.kind === 'activity') onOpenActivityRef.current(tap.id);
          else if (tap?.kind === 'markDone' && tapped) askMarkDoneRef.current(tapped);
        } else if (outcome?.kind === 'drop') {
          const { from, to } = outcome;
          const move = dropMove(daysRef.current, from, to, earliestRef.current);
          if (move && !busyRef.current) void saveMoveRef.current(from, to, move);
        }
      },
      onPanResponderTerminate: reset,
    }),
  ).current;

  const dragging = dragIndex !== null;
  const draggedDay = dragIndex !== null ? days[dragIndex] : null;

  return (
    <View ref={wrapRef} style={styles.weekWrap}>
      <ScreenScroll
        ref={scrollRef}
        scrollEnabled={!dragging}
        onScroll={onScroll}
        scrollEventThrottle={16}
        onLayout={(e) => {
          viewportH.current = e.nativeEvent.layout.height;
        }}
        onContentSizeChange={(_w, h) => {
          contentH.current = h;
        }}
        contentContainerStyle={{ paddingBottom: 100 + insets.bottom }}
      >
        {note ? (
          <Text variant="meta" color="textSecondary" style={[styles.body, styles.watchNote]}>
            {note}
          </Text>
        ) : null}
        {/* The list takes the touch whole: it outlives the drag's swap of a card for "Moving from here…", so the
            touch's end still reaches it (lost if the view it began on goes). Rows can hold no buttons of their own:
            a tap opens the day through `dayTap`. */}
        <View
          ref={listRef}
          pointerEvents="box-only"
          onLayout={onListLayout}
          style={[styles.body, styles.dayList]}
          {...pan.panHandlers}
        >
          {days.map((day, i) => {
            const ghost = !dragging ? null : i === dragIndex ? 'source' : i === targetIndex ? 'target' : null;
            return (
              <View
                key={`${day.weekday}-${day.date}`}
                onLayout={(e: LayoutChangeEvent) => {
                  const { y, height } = e.nativeEvent.layout;
                  rowLayouts.current[i] = { y, h: height };
                }}
              >
                <DayRow
                  day={day}
                  dimmed={dragging && ghost === null}
                  ghost={ghost}
                  showGrip={draggable(day)}
                  markingDone={markingDone}
                />
              </View>
            );
          })}
        </View>
        {/* Hidden, not removed, while dragging: the scroll's height stays put under the finger. */}
        <View style={[styles.body, dragging && styles.hidden]} pointerEvents={dragging ? 'none' : 'auto'}>
          {footer}
        </View>
      </ScreenScroll>

      {dragging && draggedDay && (
        <>
          <Animated.View
            pointerEvents="none"
            style={[styles.floating, { top: floatY, transform: [{ rotate: '-2deg' }] }]}
          >
            <View style={styles.floatingCard}>
              <View style={styles.floatingTile}>
                <Text variant="meta" weight="700" color="accentCyan">
                  {draggedDay.weekday[0]}
                </Text>
              </View>
              <View style={styles.floatingText}>
                <Text variant="cardTitle" weight="700">
                  {draggedDay.title}
                </Text>
                <Text variant="meta" color="textSecondary">
                  {draggedDay.meta.split('·')[0].trim() || draggedDay.meta} · dragging…
                </Text>
              </View>
            </View>
          </Animated.View>
          <View
            style={[styles.hintBar, { paddingBottom: insets.bottom + 16 }]}
            onLayout={(e) => {
              hintH.current = e.nativeEvent.layout.height;
            }}
          >
            <Text variant="meta" weight="500" color="textSecondary" center>
              Release to reschedule · the rest of the week adapts
            </Text>
          </View>
        </>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  header: {
    backgroundColor: colors.bgElevated,
    paddingHorizontal: screenPadding.content,
    paddingBottom: 18,
    borderBottomLeftRadius: 24,
    borderBottomRightRadius: 24,
  },
  headerWide: { flexDirection: 'row', alignItems: 'center', gap: 20 },
  headerRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-start' },
  headerRowWide: { flex: 1, alignItems: 'center' },
  headerText: { flex: 1 },
  overline: { letterSpacing: 0.4 },
  goal: { fontSize: 23, marginTop: 3 },
  pill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 7,
    borderRadius: radii.chip,
    paddingVertical: 8,
    paddingHorizontal: 14,
  },
  pills: { alignItems: 'flex-end', gap: 8 },
  pillOff: { borderWidth: 1, borderColor: alpha.goldBorder },
  pillOn: { backgroundColor: 'rgba(224,175,104,0.15)' },
  pillMuted: { borderWidth: 1, borderColor: colors.stroke },
  stats: { flexDirection: 'row', gap: 9, marginTop: 16 },
  statsWide: { marginTop: 0, width: 380 },
  tabsRow: { paddingTop: 16, ...centredColumn(contentWidth.page) },
  tabs: { paddingHorizontal: screenPadding.content, gap: 8 },
  weekChip: { borderRadius: 11, paddingHorizontal: 18, paddingVertical: 9 },
  body: { paddingHorizontal: screenPadding.content },
  reloadBanner: { marginTop: 16 },
  weekReloadBanner: { marginTop: 16, marginHorizontal: screenPadding.content },
  // The floating drag card is absolute inside this, so it stays in the capped column; drag maths use pageY.
  weekWrap: { flex: 1, ...centredColumn(contentWidth.page) },
  pageColumn: centredColumn(contentWidth.page),
  watchNote: { paddingTop: 12 },
  dayList: { paddingTop: 16, gap: 9 },
  addBtn: { marginTop: 14 },
  hidden: { opacity: 0 },

  pausedBanner: {
    marginTop: 18,
    backgroundColor: alpha.goldBanner,
    borderWidth: 1,
    borderColor: alpha.goldBorder,
    borderRadius: 18,
    padding: 20,
  },
  pausedHead: { flexDirection: 'row', alignItems: 'center', gap: 10, marginBottom: 10 },
  pausedTitle: { fontSize: 19 },
  pausedCopy: { marginBottom: 16 },
  resumeBtn: { paddingVertical: 15, borderRadius: radii.input },
  pausedTabs: { flexDirection: 'row', gap: 8, marginTop: 18, opacity: 0.4 },
  onHold: { marginTop: 16, gap: 9, opacity: 0.35 },
  addedRuns: { marginTop: 22, gap: 9 },
  onHoldRow: { flexDirection: 'row', gap: 12, alignItems: 'center' },
  dayCol: { width: 34, alignItems: 'center' },
  onHoldWeekday: { fontSize: 10, marginBottom: 1 },
  onHoldCard: {
    flex: 1,
    backgroundColor: colors.card,
    borderRadius: radii.input,
    paddingVertical: 13,
    paddingHorizontal: 13,
  },

  floating: { position: 'absolute', left: 24, right: 24 },
  floatingCard: {
    backgroundColor: colors.card,
    borderWidth: 1.5,
    borderColor: colors.accentCyan,
    borderRadius: radii.card,
    paddingVertical: 14,
    paddingHorizontal: 15,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 22 },
    shadowOpacity: 0.6,
    shadowRadius: 24,
    elevation: 20,
  },
  floatingTile: {
    width: 36,
    height: 36,
    borderRadius: 10,
    backgroundColor: alpha.cyanTile,
    alignItems: 'center',
    justifyContent: 'center',
  },
  floatingText: { flex: 1 },
  hintBar: {
    position: 'absolute',
    left: 0,
    right: 0,
    bottom: 0,
    backgroundColor: colors.bgElevated,
    borderTopWidth: 1,
    borderTopColor: colors.stroke,
    paddingTop: 16,
    paddingHorizontal: 20,
  },
});
