import React, { useMemo, useRef, useState } from 'react';
import {
  View,
  Pressable,
  Animated,
  PanResponder,
  StyleSheet,
  LayoutChangeEvent,
} from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { useRouter } from 'expo-router';
import { Text, Button, ScreenScroll, StatTile, Chip, ServerLoadState, ErrorBanner, SERVER_ERROR } from '@/components';
import { Pause } from '@/components/icons';
import { fetchPlan } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { reloadFailed, serverLoadState } from '@/api/serverLoadState';
import { AddRunSheet } from '@/features/plan/AddRunSheet';
import { DayRow } from '@/features/plan/DayRow';
import { MultiWeek } from '@/features/plan/MultiWeek';
import { PlanView, toPlanView } from '@/features/plan/planView';
import { PausePlanSheet } from '@/features/PausePlanSheet';
import { usePlanPause } from '@/features/usePlanPause';
import { useStore } from '@/state/store';
import { PlanDay } from '@/state/types';
import { colors, radius as radii, screenPadding, alpha } from '@/theme';

const CARD_HEIGHT = 58;
const LONG_PRESS_MS = 240;
const ALL_WEEKS = -1;

/** Plan / Calendar — week view · multi-week · reschedule · paused, from the server's plan. */
export default function Plan() {
  const insets = useSafeAreaInsets();
  const { settings } = useStore();
  const result = useServerData(fetchPlan);
  const { pause, resume, busy } = usePlanPause(result.reload);
  const { data } = result;
  const state = serverLoadState(result, (d) => 'state' in d);
  const view = useMemo(() => (data && !('state' in data) ? toPlanView(data, settings.units) : null), [data, settings.units]);
  const paused = !!view && view.paused;
  const onReloadFailed = reloadFailed(result) ? result.reload : undefined;

  // A week index or ALL_WEEKS; null opens on the week holding today.
  const [tab, setTab] = useState<number | null>(null);
  const [pauseOpen, setPauseOpen] = useState(false);
  const [addOpen, setAddOpen] = useState(false);
  const router = useRouter();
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
    body = <PausedPlan view={view} onResume={resume} busy={busy} onReloadFailed={onReloadFailed} />;
  } else {
    body = (
      <>
        {onReloadFailed ? (
          <ErrorBanner {...SERVER_ERROR} onRetry={onReloadFailed} style={styles.weekReloadBanner} />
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
          <ScreenScroll contentContainerStyle={[styles.body, { paddingBottom: 100 + insets.bottom }]}>
            <MultiWeek weeks={view.weeks} sessionsTotal={view.tiles.sessions.total} />
          </ScreenScroll>
        ) : (
          // Keyed by week so the drag gesture starts fresh on each week's days.
          <ReschedulableWeek
            key={selected}
            days={view.weeks[selected].days}
            onOpenAdded={(id) => router.push({ pathname: '/workout', params: { id } })}
            footer={<Button label="Add a run" variant="outline" onPress={() => setAddOpen(true)} style={styles.addBtn} />}
          />
        )}
      </>
    );
  }

  return (
    <View style={styles.root}>
      <View style={[styles.header, { paddingTop: insets.top + 8 }]}>
        <View style={styles.headerRow}>
          <View style={styles.headerText}>
            <Text variant="overline" color="textMuted" style={styles.overline}>
              Your plan
            </Text>
            {view ? (
              <Text variant="h2" style={styles.goal}>
                {view.goalTitle}
              </Text>
            ) : null}
          </View>
          {view ? <PausePill paused={paused} onPress={() => setPauseOpen(true)} /> : null}
        </View>

        {view && !paused && (
          <View style={styles.stats}>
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
          addFrom={data.addFrom}
          today={data.today}
          units={settings.units}
          onChanged={result.reload}
        />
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

function PausePill({ paused, onPress }: { paused: boolean; onPress: () => void }) {
  return (
    <Pressable
      disabled={paused}
      onPress={onPress}
      style={[styles.pausePill, paused ? styles.pausePillOn : styles.pausePillOff]}
    >
      <Pause size={13} color={colors.gold} fill={colors.gold} strokeWidth={0} />
      <Text variant="meta" weight="600" color="gold">
        {paused ? 'Paused' : 'Pause'}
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
}: {
  view: PlanView;
  onResume: () => void;
  busy: boolean;
  /** Set when the latest reload failed: shows the server warning with Try again above the stale plan. */
  onReloadFailed?: () => void;
}) {
  const insets = useSafeAreaInsets();
  const onHold = view.weeks[view.currentWeekIndex].days.filter(
    (d) => d.type !== 'rest' && d.status !== 'done' && d.status !== 'skipped',
  );
  return (
    <ScreenScroll contentContainerStyle={[styles.body, { paddingBottom: 100 + insets.bottom }]}>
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
          <View key={d.date} style={styles.onHoldRow}>
            <View style={styles.dayCol}>
              <Text variant="overline" weight="700" color="textMuted" style={styles.onHoldWeekday}>
                {d.weekday}
              </Text>
              <Text variant="cardTitle" weight="700" color="textSecondary">
                {d.date}
              </Text>
            </View>
            <View style={styles.onHoldCard}>
              <Text variant="bodySmall" weight="600" color="textSecondary">
                {d.title} · on hold
              </Text>
            </View>
          </View>
        ))}
      </View>
    </ScreenScroll>
  );
}

/**
 * Week view with long-press drag-to-reschedule. Long-press a session, drag it
 * over another day, release to move it — the rest of the week adapts.
 */
function ReschedulableWeek({
  days: serverDays,
  onOpenAdded,
  footer,
}: {
  days: PlanDay[];
  /** A tap on a day with a run she added opens it. */
  onOpenAdded: (id: string) => void;
  /** Below the days, outside the drag gesture so its taps get through. */
  footer: React.ReactNode;
}) {
  const insets = useSafeAreaInsets();
  const [days, setDays] = useState<PlanDay[]>(serverDays);
  // The gesture is made once: it reads the latest days and callback through refs.
  const latest = useRef({ days, onOpenAdded });
  latest.current = { days, onOpenAdded };

  // Re-seed when a new reply arrives: moves stay local until CAD-43.
  const seededFrom = useRef(serverDays);
  if (seededFrom.current !== serverDays) {
    seededFrom.current = serverDays;
    setDays(serverDays);
  }

  const [dragIndex, setDragIndex] = useState<number | null>(null);
  const [targetIndex, setTargetIndex] = useState<number | null>(null);
  const floatY = useRef(new Animated.Value(0)).current;

  const rowLayouts = useRef<{ y: number; h: number }[]>([]);
  const listPageY = useRef(0);
  const listRef = useRef<View>(null);
  const grabbedRef = useRef<number | null>(null);
  const targetRef = useRef<number | null>(null);
  const longPressTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const grabStartY = useRef(0);

  const onListLayout = () => {
    listRef.current?.measureInWindow((_x, y) => {
      listPageY.current = y;
    });
  };

  // A day with a run she added isn't draggable: a tap opens that run instead.
  const draggable = (d?: PlanDay) =>
    !!d &&
    !d.addedRunId &&
    d.type !== 'rest' &&
    d.status !== 'done' &&
    d.status !== 'skipped' &&
    d.status !== 'onhold';

  const indexAtPageY = (pageY: number) => {
    const rel = pageY - listPageY.current;
    for (let i = 0; i < rowLayouts.current.length; i++) {
      const r = rowLayouts.current[i];
      if (r && rel >= r.y && rel <= r.y + r.h) return i;
    }
    return rel < 0 ? 0 : days.length - 1;
  };

  const clearTimer = () => {
    if (longPressTimer.current) {
      clearTimeout(longPressTimer.current);
      longPressTimer.current = null;
    }
  };

  const reset = () => {
    clearTimer();
    grabbedRef.current = null;
    targetRef.current = null;
    setDragIndex(null);
    setTargetIndex(null);
  };

  const pan = useRef(
    PanResponder.create({
      // Own the gesture on the list so long-press → drag works reliably.
      onStartShouldSetPanResponderCapture: () => true,
      onMoveShouldSetPanResponderCapture: () => true,
      onPanResponderGrant: (e) => {
        const pageY = e.nativeEvent.pageY;
        grabStartY.current = pageY;
        const idx = indexAtPageY(pageY);
        if (draggable(days[idx])) {
          longPressTimer.current = setTimeout(() => {
            grabbedRef.current = idx;
            targetRef.current = idx;
            floatY.setValue(pageY - CARD_HEIGHT / 2 - listPageY.current);
            setDragIndex(idx);
            setTargetIndex(idx);
          }, LONG_PRESS_MS);
        }
      },
      onPanResponderMove: (e) => {
        const pageY = e.nativeEvent.pageY;
        if (grabbedRef.current === null) {
          // Not yet dragging — a real drag/scroll cancels the pending long-press.
          if (Math.abs(pageY - grabStartY.current) > 10) clearTimer();
          return;
        }
        floatY.setValue(pageY - CARD_HEIGHT / 2 - listPageY.current);
        const idx = indexAtPageY(pageY);
        if (idx !== targetRef.current) {
          targetRef.current = idx;
          setTargetIndex(idx);
        }
      },
      onPanResponderRelease: (e) => {
        const pageY = e.nativeEvent.pageY;
        if (grabbedRef.current === null && Math.abs(pageY - grabStartY.current) <= 10) {
          const addedRunId = latest.current.days[indexAtPageY(pageY)]?.addedRunId;
          if (addedRunId) latest.current.onOpenAdded(addedRunId);
        }
        const from = grabbedRef.current;
        const to = targetRef.current;
        if (from !== null && to !== null && from !== to) {
          setDays((prev) => {
            const next = [...prev];
            const [moved] = next.splice(from, 1);
            next.splice(to, 0, moved);
            return next;
          });
        }
        reset();
      },
      onPanResponderTerminate: reset,
    }),
  ).current;

  const dragging = dragIndex !== null;
  const draggedDay = dragIndex !== null ? days[dragIndex] : null;

  return (
    <View style={styles.weekWrap}>
      <View ref={listRef} onLayout={onListLayout} style={[styles.body, styles.dayList]} {...pan.panHandlers}>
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
              />
            </View>
          );
        })}
      </View>
      {!dragging ? <View style={styles.body}>{footer}</View> : null}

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
          <View style={[styles.hintBar, { paddingBottom: insets.bottom + 16 }]}>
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
  headerRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'flex-start' },
  headerText: { flex: 1 },
  overline: { letterSpacing: 0.4 },
  goal: { fontSize: 23, marginTop: 3 },
  pausePill: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 7,
    borderRadius: radii.chip,
    paddingVertical: 8,
    paddingHorizontal: 14,
  },
  pausePillOff: { borderWidth: 1, borderColor: alpha.goldBorder },
  pausePillOn: { backgroundColor: 'rgba(224,175,104,0.15)' },
  stats: { flexDirection: 'row', gap: 9, marginTop: 16 },
  tabsRow: { paddingTop: 16 },
  tabs: { paddingHorizontal: screenPadding.content, gap: 8 },
  weekChip: { borderRadius: 11, paddingHorizontal: 18, paddingVertical: 9 },
  body: { paddingHorizontal: screenPadding.content },
  reloadBanner: { marginTop: 16 },
  weekReloadBanner: { marginTop: 16, marginHorizontal: screenPadding.content },
  weekWrap: { flex: 1 },
  dayList: { paddingTop: 16, gap: 9 },
  addBtn: { marginTop: 14 },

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
