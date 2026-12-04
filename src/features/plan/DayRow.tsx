import React from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { Text } from '@/components';
import { Check, Dumbbell, Moon, Plus, RunFigure, GripDots } from '@/components/icons';
import { titleCaseWeekday } from '@/state/dates';
import { PlanDay } from '@/state/types';
import { colors, radius as radii, alpha } from '@/theme';

type Ghost = 'source' | 'target' | null;

interface DayRowProps {
  day: PlanDay;
  onLongPress?: () => void;
  dimmed?: boolean;
  ghost?: Ghost;
  /** Show the drag grip handle (draggable upcoming/today sessions). */
  showGrip?: boolean;
  /** A Mark done is saving: its label is dimmed. */
  markingDone?: boolean;
}

function DayColumn({ day }: { day: PlanDay }) {
  const today = day.status === 'today';
  return (
    <View style={styles.dayCol}>
      <Text variant="overline" weight="700" color={today ? 'accentCyan' : 'textMuted'} style={styles.weekday}>
        {day.weekday}
      </Text>
      <Text variant="cardTitle" weight="700" color={day.type === 'rest' ? 'textMuted' : 'text'}>
        {day.date}
      </Text>
    </View>
  );
}

/** A single day + its session card. Handles done/rest/today/upcoming/long + drag ghosts. */
export function DayRow({ day, onLongPress, dimmed, ghost, showGrip, markingDone }: DayRowProps) {
  // Drag ghost states take over the card slot.
  if (ghost === 'source') {
    return (
      <View style={[styles.row, styles.dim]}>
        <DayColumn day={day} />
        <View style={styles.sourceGhost}>
          <Text variant="meta" weight="500" color="textMuted">
            Moving from here…
          </Text>
        </View>
      </View>
    );
  }
  if (ghost === 'target') {
    return (
      <View style={styles.row}>
        <DayColumn day={day} />
        <View style={styles.targetGhost}>
          <Plus size={16} color={colors.accentCyan} strokeWidth={2} />
          <Text variant="meta" weight="600" color="accentCyan">
            Drop here — move to {titleCaseWeekday(day.weekday)}
          </Text>
        </View>
      </View>
    );
  }

  const isToday = day.status === 'today';
  const isDone = day.status === 'done';
  // Missed, skipped or on hold: muted, never draggable.
  const isMuted = day.status === 'missed' || day.status === 'skipped' || day.status === 'onhold';

  if (day.type === 'rest' && day.strength) {
    return (
      <View style={[styles.row, dimmed && styles.dim]}>
        <DayColumn day={day} />
        <StrengthCard strength={day.strength} markingDone={markingDone} />
      </View>
    );
  }

  if (day.type === 'rest') {
    return (
      <View style={[styles.row, dimmed && styles.dim]}>
        <DayColumn day={day} />
        <View style={styles.restCard}>
          <Moon size={16} color={colors.textMuted} strokeWidth={1.8} />
          <Text variant="meta" weight="500" color="textMuted">
            Rest day
          </Text>
        </View>
      </View>
    );
  }

  const tileColor = isDone
    ? colors.accentGreen
    : isToday
      ? alpha.cyanTile
      : colors.cardInset;
  const iconColor = day.type === 'long' ? colors.gold : isToday ? colors.accentCyan : colors.textSecondary;

  const runCard = (
    <Pressable onLongPress={onLongPress} delayLongPress={220} style={[styles.card, isToday && styles.cardToday]}>
      <View style={[styles.tile, { backgroundColor: tileColor }]}>
        {isDone ? (
          <Check size={18} color={colors.onAccent} strokeWidth={2.6} />
        ) : (
          <RunFigure size={17} color={iconColor} strokeWidth={1.9} />
        )}
      </View>
      <View style={styles.cardText}>
        <View style={styles.titleRow}>
          <Text variant="cardTitle" weight={isToday ? '700' : '600'} style={styles.title}>
            {day.title}
          </Text>
          {isToday && (
            <View style={styles.todayChip}>
              <Text variant="overline" weight="700" color="accentCyan" style={styles.todayChipText}>
                Today
              </Text>
            </View>
          )}
        </View>
        {day.meta ? (
          <Text variant="meta" color="textSecondary">
            {day.meta}
          </Text>
        ) : null}
      </View>
      {showGrip && !isDone && !isMuted ? <GripDots size={16} color={colors.textMuted} /> : null}
    </Pressable>
  );

  // A run sharing its day with a strength day (one she added, or a run a resume moved) shows both.
  if (day.strength) {
    return (
      <View style={[styles.row, dimmed && styles.dim]}>
        <DayColumn day={day} />
        <View style={styles.stack}>
          <View style={isMuted && styles.dim}>{runCard}</View>
          <StrengthCard strength={day.strength} markingDone={markingDone} />
        </View>
      </View>
    );
  }

  return (
    <View style={[styles.row, (dimmed || isMuted) && styles.dim]}>
      <DayColumn day={day} />
      {runCard}
    </View>
  );
}

/**
 * A strength day's card: dumbbell, title and its exercises line; muted once skipped, on hold or past. A past day she
 * can still mark done says so (a tap on the day asks; the week's drag gesture owns the touches).
 */
function StrengthCard({ strength, markingDone }: { strength: NonNullable<PlanDay['strength']>; markingDone?: boolean }) {
  const today = strength.status === 'today';
  const muted = strength.status === 'skipped' || strength.status === 'onhold' || strength.status === 'past';
  return (
    <View style={[styles.card, today && styles.cardToday]}>
      <View style={[styles.cardRowInner, muted && styles.dim]}>
        <View style={[styles.tile, { backgroundColor: today ? alpha.cyanTile : colors.cardInset }]}>
          <Dumbbell size={17} color={today ? colors.accentCyan : colors.textSecondary} strokeWidth={1.9} />
        </View>
        <View style={styles.cardText}>
          <Text variant="cardTitle" weight={today ? '700' : '600'} style={styles.title}>
            {strength.title}
          </Text>
          <Text variant="meta" color="textSecondary">
            {strength.meta}
          </Text>
        </View>
      </View>
      {strength.markDoneId ? (
        <View style={[styles.markDone, markingDone && styles.dim]} accessibilityState={{ disabled: !!markingDone }}>
          <Check size={16} color={colors.accentGreen} strokeWidth={2.2} />
          <Text variant="meta" weight="600" color="accentGreen">
            Mark done
          </Text>
        </View>
      ) : null}
    </View>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: 'row', gap: 12, alignItems: 'center' },
  dim: { opacity: 0.4 },
  stack: { flex: 1, gap: 6 },
  dayCol: { width: 34, alignItems: 'center' },
  weekday: { fontSize: 10, marginBottom: 1 },
  card: {
    flex: 1,
    backgroundColor: colors.card,
    borderRadius: radii.input,
    paddingVertical: 12,
    paddingHorizontal: 13,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 11,
  },
  cardToday: { borderWidth: 1.5, borderColor: colors.accentCyan },
  tile: {
    width: 32,
    height: 32,
    borderRadius: 9,
    alignItems: 'center',
    justifyContent: 'center',
  },
  cardText: { flex: 1 },
  cardRowInner: { flex: 1, flexDirection: 'row', alignItems: 'center', gap: 11 },
  markDone: { flexDirection: 'row', alignItems: 'center', gap: 4 },
  titleRow: { flexDirection: 'row', alignItems: 'center', gap: 7 },
  title: { fontSize: 15 },
  todayChip: {
    backgroundColor: alpha.cyanTile,
    borderRadius: 5,
    paddingHorizontal: 6,
    paddingVertical: 2,
  },
  todayChipText: { fontSize: 9, letterSpacing: 0.4 },
  restCard: {
    flex: 1,
    borderWidth: 1,
    borderColor: colors.stroke,
    borderStyle: 'dashed',
    borderRadius: radii.input,
    paddingVertical: 11,
    paddingHorizontal: 13,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
  },
  sourceGhost: {
    flex: 1,
    borderWidth: 1,
    borderColor: colors.stroke,
    borderStyle: 'dashed',
    borderRadius: radii.input,
    paddingVertical: 12,
    paddingHorizontal: 13,
  },
  targetGhost: {
    flex: 1,
    borderWidth: 1.5,
    borderColor: colors.accentCyan,
    borderStyle: 'dashed',
    backgroundColor: 'rgba(42,195,222,0.08)',
    borderRadius: radii.input,
    paddingVertical: 14,
    paddingHorizontal: 13,
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 8,
  },
});
