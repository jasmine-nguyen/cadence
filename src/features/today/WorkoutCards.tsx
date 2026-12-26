import React from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import { BriefingHeader, BriefingPanel, Text, Button } from '@/components';
import { Lightbulb, AlignLeft, ArrowRight, ChevronRight, Check, Clock, Dumbbell, Trophy } from '@/components/icons';
import { Workout } from '@/state/types';
import type { StrengthCard, TodayCard } from './todayView';
import type { EaseAction } from '@/features/plan/easeAction';
import { RunFeelGuidance } from '@/features/workout/RunFeelGuidance';
import { NO_EXERCISES_YET } from '@/features/workout/strengthView';
import { colors, radius as radii, alpha } from '@/theme';

/** Green→transparent accent rail down the left edge of the workout card. */
function AccentRail({ solid = false }: { solid?: boolean }) {
  if (solid) return <View style={[styles.rail, { backgroundColor: colors.accentGreen }]} />;
  return (
    <LinearGradient
      colors={[colors.accentGreen, 'rgba(158,206,106,0)']}
      style={styles.rail}
      start={{ x: 0.5, y: 0 }}
      end={{ x: 0.5, y: 1 }}
    />
  );
}

/** "Wednesday 25 Nov · ~40 min", or just the date when there are no minutes. */
function metaLine(workout: TodayCard): string {
  return workout.metaLabel ? `${workout.dateLabel} · ${workout.metaLabel}` : workout.dateLabel;
}

/** The row that opens a card's detail page. */
function ViewWorkoutRow({ onPress }: { onPress: () => void }) {
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="button"
      accessibilityLabel="View full workout"
      style={({ pressed }) => [styles.viewRow, pressed && styles.pressed]}
    >
      <AlignLeft size={18} color={colors.textSecondary} strokeWidth={1.8} />
      <Text variant="bodySmall" style={styles.viewLabel}>
        View full workout
      </Text>
      <ChevronRight size={16} color={colors.textMuted} strokeWidth={2.2} />
    </Pressable>
  );
}

/** Today · Planned — workout card with the "why today" briefing (hidden when there's none); dimmed once missed. */
export function PlannedWorkoutCard({
  workout,
  onOpen,
}: {
  workout: TodayCard;
  onOpen: () => void;
}) {
  return (
    <View style={[styles.cardRow, workout.missed && styles.dimmed]}>
      <AccentRail />
      <View style={styles.cardBody}>
        <View style={styles.checkbox} />
        <Text variant="cardTitleLarge">{workout.title}</Text>
        <Text variant="body" color="textSecondary" style={styles.meta}>
          {metaLine(workout)}
        </Text>
        {workout.target ? (
          <Text variant="body" color="textSecondary" style={styles.meta}>
            {workout.target}
          </Text>
        ) : null}

        {workout.why ? (
          <BriefingPanel icon={Lightbulb} label="Why today" style={styles.whyBriefing}>
            <Text variant="bodySmall">{workout.why}</Text>
          </BriefingPanel>
        ) : null}

        {workout.guidance ? <RunFeelGuidance guidance={workout.guidance} style={styles.guidance} /> : null}

        <ViewWorkoutRow onPress={onOpen} />
      </View>
    </View>
  );
}

/** Today's strength day: its title, then each exercise with its sets; a row opening its page, a Mark done row, and a skip row that opens the
 * skip sheet. Mark done and skip are disabled while either is saving (`busy`). */
export function StrengthWorkoutCard({
  strength,
  busy,
  onOpen,
  onSkip,
  onMarkDone,
}: {
  strength: StrengthCard;
  busy: boolean;
  onOpen: () => void;
  onSkip: () => void;
  onMarkDone: () => void;
}) {
  return (
    <View style={[styles.cardRow, styles.strengthCard]}>
      <AccentRail />
      <View style={styles.cardBody}>
        <View style={styles.strengthHead}>
          <Dumbbell size={18} color={colors.accentCyan} strokeWidth={1.9} />
          <Text variant="overline" color="accentCyan" style={styles.whyLabel}>
            Strength · Gym Monster
          </Text>
        </View>
        <Text variant="cardTitleLarge">{strength.title}</Text>
        {strength.exercises.length ? (
          <View style={styles.whyPanel}>
            {strength.exercises.map((exercise, index) => (
              <View key={index} style={styles.exerciseRow}>
                <Text variant="bodySmall" weight="600" style={styles.viewLabel}>
                  {exercise.title}
                </Text>
                <Text variant="bodySmall" color="textSecondary">
                  {exercise.detail}
                </Text>
              </View>
            ))}
          </View>
        ) : (
          <Text variant="body" color="textSecondary" style={styles.meta}>
            {NO_EXERCISES_YET}
          </Text>
        )}
        <ViewWorkoutRow onPress={onOpen} />
        {strength.toDo ? (
          <>
            <Pressable
              onPress={onMarkDone}
              disabled={busy}
              accessibilityState={{ disabled: busy }}
              style={({ pressed }) => [styles.viewRow, pressed && styles.pressed, busy && styles.busyRow]}
            >
              <Check size={18} color={colors.accentGreen} strokeWidth={2.2} />
              <Text variant="bodySmall" color="accentGreen" style={styles.viewLabel}>
                Mark done
              </Text>
            </Pressable>
            <Pressable
              onPress={onSkip}
              disabled={busy}
              accessibilityState={{ disabled: busy }}
              style={({ pressed }) => [styles.viewRow, pressed && styles.pressed, busy && styles.busyRow]}
            >
              <ArrowRight size={18} color={colors.red} strokeWidth={1.8} />
              <Text variant="bodySmall" color="red" style={styles.viewLabel}>
                Skip strength
              </Text>
            </Pressable>
          </>
        ) : null}
      </View>
    </View>
  );
}

type WorkoutResult = { distance: string; time: string; pace: string };

/** Today · Completed — green rail, completed chip, result stats. */
export function CompletedWorkoutCard({
  workout,
  result,
}: {
  workout: Pick<Workout, 'title' | 'dateLabel'>;
  result: WorkoutResult;
}) {
  return (
    <View style={styles.cardRow}>
      <AccentRail solid />
      <View style={styles.cardBody}>
        <View style={styles.checkboxDone}>
          <Check size={18} color={colors.onAccent} strokeWidth={2.6} />
        </View>
        <View style={styles.completedChip}>
          <Text variant="overline" weight="700" color="accentGreen" style={styles.completedChipText}>
            Completed
          </Text>
        </View>
        <Text variant="cardTitleLarge">{workout.title}</Text>
        <Text variant="body" color="textSecondary" style={styles.meta}>
          {workout.dateLabel}
        </Text>
        <View style={styles.stats}>
          <Stat label="Distance" value={result.distance} />
          <Stat label="Time" value={result.time} />
          <Stat label="Avg pace" value={result.pace} />
        </View>
      </View>
    </View>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <View>
      <Text variant="meta" color="textSecondary" style={styles.statLabel}>
        {label}
      </Text>
      <Text variant="cardTitle" weight="700" style={styles.statValue}>
        {value}
      </Text>
    </View>
  );
}

/** Today · Error — dimmed card, briefing unavailable offline. No run known yet: just a note. */
export function ErrorWorkoutCard({ workout }: { workout: TodayCard | null }) {
  return (
    <View style={[styles.cardRow, styles.dimmed]}>
      <AccentRail />
      <View style={styles.cardBody}>
        {workout ? (
          <>
            <Text variant="cardTitleLarge">{workout.title}</Text>
            <Text variant="body" color="textSecondary" style={styles.meta}>
              {metaLine(workout)}
            </Text>
          </>
        ) : null}
        <View style={[styles.offlineRow, !workout && styles.offlineOnly]}>
          <Clock size={16} color={colors.textMuted} strokeWidth={1.8} />
          <Text variant="meta" color="textMuted">
            {workout ? 'Briefing unavailable offline' : "Today's workout shows once Cadence is reachable"}
          </Text>
        </View>
      </View>
    </View>
  );
}

/** Today · Completed — "NICE WORK" briefing. The feedback prompt shows only with `onFeedback` (not rated yet), Summary only
 * with `onSummary` (a real run); Summary alone fills the row. */
export function NiceWorkCard({
  briefing,
  onFeedback,
  onSummary,
}: {
  briefing: string;
  onFeedback?: () => void;
  onSummary?: () => void;
}) {
  return (
    <View style={styles.niceCard}>
      <BriefingHeader icon={Lightbulb} label="Nice work" />
      <Text variant="bodySmall" style={styles.niceCopy}>
        {briefing}
      </Text>
      <View style={styles.niceActions}>
        {onFeedback ? (
          <Button label="How did it feel?" onPress={onFeedback} style={styles.feelBtn} full={false} />
        ) : null}
        {onSummary ? (
          <Button
            label="Summary"
            variant="secondary"
            full={false}
            onPress={onSummary}
            style={onFeedback ? styles.summaryBtn : styles.feelBtn}
          />
        ) : null}
      </View>
    </View>
  );
}

/**
 * Today's offer to ease the plan, shown when 2 of her last 3 rated runs felt hard: hold next week or slow the pace
 * (both on Plan, through `onEase`), or "Not now" to hide it until 2 more hard ratings.
 */
export function EaseOfferCard({
  onEase,
  onDismiss,
  busy,
}: {
  onEase: (action: EaseAction) => void;
  onDismiss: () => void;
  busy: boolean;
}) {
  return (
    <View style={styles.niceCard}>
      <Text variant="cardTitle" style={styles.niceCopy}>
        Runs have felt tough lately. Ease the plan?
      </Text>
      <View style={[styles.niceActions, styles.easeActions]}>
        <Button label="Hold next week" full={false} onPress={() => onEase('hold')} style={styles.feelBtn} />
        <Button
          label="Lower intensity"
          variant="secondary"
          full={false}
          onPress={() => onEase('pace')}
          style={styles.feelBtn}
        />
      </View>
      <Button label="Not now" variant="outline" onPress={onDismiss} disabled={busy} loading={busy} />
    </View>
  );
}

/**
 * Today · Finished — replaces "Nice work" once the plan's final session is
 * done. Gold marks the achievement; the action stays cyan.
 */
export function PlanCompleteCard({ copy, onOpen }: { copy: string; onOpen?: () => void }) {
  return (
    <View style={styles.niceCard}>
      <View style={styles.goalHeader}>
        <View style={styles.trophyTile}>
          <Trophy size={20} color={colors.gold} strokeWidth={1.9} />
        </View>
        <Text variant="overline" color="gold" style={styles.whyLabel}>
          Goal reached
        </Text>
      </View>
      <Text variant="bodySmall" style={styles.niceCopy}>
        {copy}
      </Text>
      <Button label="See your journey" onPress={onOpen} style={styles.journeyBtn} />
    </View>
  );
}

const styles = StyleSheet.create({
  cardRow: {
    flexDirection: 'row',
    borderRadius: radii.cardLarge,
    overflow: 'hidden',
    backgroundColor: colors.card,
  },
  dimmed: { opacity: 0.6 },
  rail: { width: 7 },
  cardBody: { flex: 1, paddingVertical: 20, paddingRight: 20, paddingLeft: 18, position: 'relative' },
  checkbox: {
    position: 'absolute',
    top: 20,
    right: 20,
    width: 30,
    height: 30,
    borderRadius: 8,
    borderWidth: 2,
    borderColor: colors.textMuted,
  },
  checkboxDone: {
    position: 'absolute',
    top: 20,
    right: 20,
    width: 30,
    height: 30,
    borderRadius: 8,
    backgroundColor: colors.accentGreen,
    alignItems: 'center',
    justifyContent: 'center',
  },
  completedChip: {
    alignSelf: 'flex-start',
    backgroundColor: alpha.greenFill,
    borderRadius: 8,
    paddingVertical: 4,
    paddingHorizontal: 9,
    marginBottom: 8,
  },
  completedChipText: { letterSpacing: 0.4 },
  meta: { marginTop: 3 },
  whyPanel: {
    marginTop: 16,
    backgroundColor: colors.cardInsetDeep,
    borderRadius: 14,
    padding: 14,
  },
  whyBriefing: { marginTop: 16 },
  guidance: { marginTop: 12 },
  whyLabel: { letterSpacing: 0.4 },
  viewRow: {
    marginTop: 12,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 11,
    backgroundColor: colors.cardInsetDeep,
    borderRadius: 13,
    paddingVertical: 13,
    paddingHorizontal: 14,
  },
  viewLabel: { flex: 1 },
  strengthCard: { marginTop: 14 },
  strengthHead: { flexDirection: 'row', alignItems: 'center', gap: 8, marginBottom: 6 },
  exerciseRow: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 4 },
  stats: { flexDirection: 'row', gap: 20, marginTop: 16 },
  statLabel: { fontSize: 12 },
  statValue: { fontSize: 18, marginTop: 2 },
  offlineRow: { flexDirection: 'row', alignItems: 'center', gap: 9, marginTop: 16 },
  offlineOnly: { marginTop: 0 },
  niceCard: {
    marginTop: 14,
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 18,
    paddingHorizontal: 20,
  },
  niceCopy: { marginBottom: 14 },
  niceActions: { flexDirection: 'row', gap: 10 },
  feelBtn: { flex: 1, paddingVertical: 13, borderRadius: 12 },
  easeActions: { marginBottom: 10 },
  summaryBtn: { paddingVertical: 13, paddingHorizontal: 16, borderRadius: 12 },
  goalHeader: { flexDirection: 'row', alignItems: 'center', gap: 11, marginBottom: 10 },
  trophyTile: {
    width: 34,
    height: 34,
    borderRadius: 9,
    backgroundColor: alpha.goldTile,
    alignItems: 'center',
    justifyContent: 'center',
  },
  journeyBtn: { paddingVertical: 13, borderRadius: 12 },
  pressed: { opacity: 0.85 },
  busyRow: { opacity: 0.4 },
});
