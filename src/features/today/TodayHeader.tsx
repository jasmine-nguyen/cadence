import React from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { Text, ProgressRing, useHeaderTopPadding, useTopRightClearance } from '@/components';
import { Bell, ChevronRight, Pause } from '@/components/icons';
import { WeekDay } from '@/state/types';
import { colors, radius as radii, screenPadding } from '@/theme';

interface HeaderProps {
  week: WeekDay[];
  /** Tapping the bell surfaces the coach check-in; the bell shows only when it's set. */
  onBell?: () => void;
  /** A dot on the bell: the missed-runs check-in is due. */
  badge?: boolean;
}

interface WeekLabelProps {
  variant: 'planned' | 'completed';
  weekLabel: string;
  /** Week ring fill, 0–1. */
  progress: number;
  /** Tapping the week label opens its week in Plan. */
  onOpenWeek: () => void;
}

/** A paused header says "Paused" in place of the week label, and that opens nothing. */
type TodayHeaderProps = HeaderProps & (WeekLabelProps | { variant: 'paused' });

const dotColor: Record<NonNullable<WeekDay['dot']>, string> = {
  done: colors.accentGreen,
  scheduled: colors.accentGreen,
  today: colors.accentCyan,
};

/** Elevated header: bell, week ring + label (opens Plan), week strip. */
export function TodayHeader(props: TodayHeaderProps) {
  const { variant, week, onBell, badge } = props;
  const paddingTop = useHeaderTopPadding(8);
  const clearance = useTopRightClearance();
  const paused = variant === 'paused';
  const completed = variant === 'completed';

  return (
    <View style={[styles.header, { paddingTop }]}>
      <View style={[styles.topRow, clearance]}>
        <View style={styles.side}>
          {onBell && (
            <Pressable
              hitSlop={14}
              onPress={onBell}
              accessibilityRole="button"
              accessibilityLabel={badge ? 'Coach notifications, check-in waiting' : 'Coach notifications'}
            >
              <Bell size={22} color={colors.text} strokeWidth={1.7} />
              {badge && <View style={styles.badge} />}
            </Pressable>
          )}
        </View>

        {props.variant === 'paused' ? (
          <View style={styles.centerLabel}>
            <Pause size={16} color={colors.gold} fill={colors.gold} strokeWidth={0} />
            <Text variant="cardTitle" weight="700" color="textSecondary" style={styles.weekText}>
              Paused
            </Text>
          </View>
        ) : (
          <Pressable
            style={styles.centerLabel}
            hitSlop={10}
            onPress={props.onOpenWeek}
            accessibilityRole="button"
            accessibilityLabel={`${props.weekLabel}, open this week in your plan`}
          >
            <ProgressRing
              size={28}
              strokeWidth={4}
              progress={props.progress}
              color={completed ? colors.accentGreen : colors.accentCyan}
              trackColor={colors.stroke}
            />
            <Text variant="cardTitle" weight="700" style={styles.weekText}>
              {props.weekLabel}
            </Text>
            <ChevronRight size={15} color={colors.textSecondary} strokeWidth={2.4} />
          </Pressable>
        )}

        <View style={styles.side} />
      </View>

      <View style={[styles.weekStrip, clearance, paused && styles.dimmed]}>
        {week.map((day) => {
          const isToday = day.isToday;
          return (
            <View key={day.weekday} style={styles.day}>
              <Text variant="overline" color="textMuted" style={styles.weekday}>
                {day.weekday}
              </Text>

              {isToday && !paused ? (
                <View style={[styles.todayDisc, completed && styles.todayDiscGreen]}>
                  <Text variant="cardTitle" weight="700" color="onAccent">
                    {day.date}
                  </Text>
                </View>
              ) : isToday && paused ? (
                <View style={styles.todayOutline}>
                  <Text variant="cardTitle" weight="600" color="textSecondary">
                    {day.date}
                  </Text>
                </View>
              ) : (
                <View style={styles.dateCell}>
                  <Text variant="cardTitle" weight="600" color="textSecondary">
                    {day.date}
                  </Text>
                </View>
              )}

              <View
                style={[
                  styles.dot,
                  day.dot && !paused ? { backgroundColor: dotColor[day.dot] } : styles.dotEmpty,
                ]}
              />
            </View>
          );
        })}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  header: {
    backgroundColor: colors.bgElevated,
    paddingHorizontal: screenPadding.content,
    paddingTop: 8,
    paddingBottom: 16,
    borderBottomLeftRadius: 24,
    borderBottomRightRadius: 24,
  },
  topRow: {
    flexDirection: 'row',
    alignItems: 'center',
  },
  /** Equal sides keep the week label centred, with or without the bell. */
  side: { flex: 1, alignItems: 'flex-start' },
  badge: {
    position: 'absolute',
    top: -1,
    right: -1,
    width: 9,
    height: 9,
    borderRadius: 4.5,
    backgroundColor: colors.accentCyan,
    borderWidth: 1.5,
    borderColor: colors.bgElevated,
  },
  centerLabel: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  weekText: { fontSize: 19 },
  weekStrip: { flexDirection: 'row', marginTop: 16 },
  dimmed: { opacity: 0.45 },
  day: { flex: 1, alignItems: 'center', gap: 9 },
  weekday: { letterSpacing: 0.5 },
  dateCell: {
    width: 36,
    height: 36,
    alignItems: 'center',
    justifyContent: 'center',
  },
  todayDisc: {
    width: 36,
    height: 36,
    borderRadius: 18,
    backgroundColor: colors.text,
    alignItems: 'center',
    justifyContent: 'center',
  },
  todayDiscGreen: { backgroundColor: colors.accentGreen },
  todayOutline: {
    width: 36,
    height: 36,
    borderRadius: 18,
    borderWidth: 1.5,
    borderColor: colors.textMuted,
    alignItems: 'center',
    justifyContent: 'center',
  },
  dot: { width: 8, height: 8, borderRadius: 3 },
  dotEmpty: { backgroundColor: 'transparent' },
});
