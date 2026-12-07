import React from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { Text, Button, SegmentedProgress } from '@/components';
import { ChevronRight, Pause, Zap } from '@/components/icons';
import { colors, radius as radii, alpha } from '@/theme';

/** Week overview card — segmented progress + workouts/minutes summary (plans set time, not distance). */
export function WeekOverviewCard({
  week,
  progress,
  onOpen,
  goalLabel = null,
}: {
  week: number;
  progress: { workoutsDone: number; workoutsTotal: number; minutesDone: number; minutesPlanned: number };
  /** A tap on the card opens this week; the arrow shows only when it's set. */
  onOpen?: () => void;
  /** "Goal · 20 Dec"; null hides the line. */
  goalLabel?: string | null;
}) {
  return (
    <Pressable
      style={styles.card}
      onPress={onOpen}
      disabled={!onOpen}
      accessibilityRole={onOpen ? 'button' : undefined}
      accessibilityLabel={onOpen ? `Open week ${week} in your plan` : undefined}
    >
      <View style={styles.cardHead}>
        <Text variant="cardTitle" weight="600">
          Week {week} overview
        </Text>
        {onOpen && <ChevronRight size={18} color={colors.textSecondary} strokeWidth={2.2} />}
      </View>
      <SegmentedProgress
        total={progress.workoutsTotal}
        filled={progress.workoutsDone}
        color={colors.accentGreen}
        height={6}
        gap={8}
        style={styles.overviewBar}
      />
      <View style={styles.overviewStats}>
        <Text variant="bodySmall" color="textSecondary">
          Workouts{' '}
          <Text variant="bodySmall" weight="600">
            {progress.workoutsDone}/{progress.workoutsTotal}
          </Text>
        </Text>
        <Text variant="bodySmall" color="textSecondary">
          Time{' '}
          <Text variant="bodySmall" weight="600">
            {progress.minutesDone}/{progress.minutesPlanned} min
          </Text>
        </Text>
      </View>
      {goalLabel ? <GoalLine label={goalLabel} /> : null}
    </Pressable>
  );
}

/** "Goal · 20 Dec" under a summary card. */
function GoalLine({ label }: { label: string }) {
  return (
    <Text variant="bodySmall" color="textSecondary" style={styles.goalLine}>
      {label}
    </Text>
  );
}

/** Today · Paused — banner + Resume plan CTA (hidden without `onResume`). */
export function PausedBanner({
  pausedAt,
  onResume,
  busy = false,
}: {
  pausedAt: string | null;
  onResume?: () => void;
  busy?: boolean;
}) {
  return (
    <View style={styles.pausedBanner}>
      <View style={styles.pausedHead}>
        <Pause size={20} color={colors.gold} fill={colors.gold} strokeWidth={0} />
        <Text variant="cardTitle" weight="700" style={styles.pausedTitle}>
          Your plan is paused
        </Text>
      </View>
      <Text variant="bodySmall" color="textSecondary" style={styles.pausedCopy}>
        No plan workouts while you're paused (runs you added are listed on Plan).{pausedAt ? ` Paused on ${pausedAt}.` : ''} Resume any
        time and we'll pick up where you left off, shifting the remaining weeks forward.
      </Text>
      {onResume ? <Button label="Resume plan" onPress={onResume} loading={busy} style={styles.resumeBtn} /> : null}
    </View>
  );
}

/** Today · Paused — dimmed "Where you left off" summary. */
export function WhereYouLeftOff({
  week,
  totalWeeks,
  progress,
  goalLabel = null,
}: {
  week: number;
  totalWeeks: number;
  progress: { workoutsDone: number; workoutsTotal: number; streak: number };
  /** "Goal · 20 Dec"; null hides the line. */
  goalLabel?: string | null;
}) {
  return (
    <View style={styles.leftOff}>
      <Text variant="cardTitle" weight="600" color="textSecondary">
        Where you left off
      </Text>
      <View style={styles.leftOffStats}>
        <LeftStat label="Week" value={`${week} of ${totalWeeks}`} />
        <LeftStat label="Workouts" value={`${progress.workoutsDone}/${progress.workoutsTotal}`} />
        <LeftStat label="Streak" value={`${progress.streak} ${progress.streak === 1 ? 'run' : 'runs'}`} />
      </View>
      {goalLabel ? <GoalLine label={goalLabel} /> : null}
    </View>
  );
}

function LeftStat({ label, value }: { label: string; value: string }) {
  return (
    <Text variant="bodySmall" color="textSecondary">
      {label}{' '}
      <Text variant="bodySmall" weight="600">
        {value}
      </Text>
    </Text>
  );
}

/** Today · Paused (and rest days) — calm rest illustration note. */
export function RestNote({
  message = "Rest is part of training.\nWe'll be here when you're ready.",
}: {
  message?: string;
}) {
  return (
    <View style={styles.restNote}>
      <View style={styles.restTile}>
        <Zap size={26} color={colors.textMuted} strokeWidth={1.8} />
      </View>
      <Text variant="bodySmall" color="textMuted" center>
        {message}
      </Text>
    </View>
  );
}

/** Designed copy (COROS sync), for the dev switcher's seeded error preview. */
export const COROS_SYNC_ERROR = {
  title: "Couldn't sync with COROS",
  message: 'Last synced 2 days ago. Your workout is still here — metrics may be out of date.',
  retryLabel: 'Retry sync',
};

/** The real COROS warning, with the last sync's `label` ('Last synced 2 days ago'). Retry only re-reads Cadence. */
export function corosSyncBanner(label: string) {
  return {
    title: "Couldn't sync with COROS",
    message: `${label}. Cadence syncs with your watch at 10pm. Your workout is still here — metrics may be out of date.`,
    retryLabel: 'Check again',
  };
}

const styles = StyleSheet.create({
  card: {
    marginTop: 14,
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 18,
    paddingHorizontal: 20,
  },
  cardHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  overviewBar: { marginTop: 16 },
  overviewStats: { flexDirection: 'row', justifyContent: 'space-between', marginTop: 13 },
  goalLine: { marginTop: 10 },

  pausedBanner: {
    marginTop: 22,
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

  leftOff: {
    marginTop: 16,
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 18,
    paddingHorizontal: 20,
    opacity: 0.7,
  },
  leftOffStats: { flexDirection: 'row', justifyContent: 'space-between', marginTop: 12 },

  restNote: { marginTop: 26, alignItems: 'center', paddingVertical: 30, paddingHorizontal: 20 },
  restTile: {
    width: 56,
    height: 56,
    borderRadius: 16,
    backgroundColor: colors.cardInset,
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 16,
  },
});
