import React from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { Text, ProgressRing, useHeaderTopPadding, useTopRightClearance } from '@/components';
import { User, Bell, ChevronDown, Pause } from '@/components/icons';
import { CalendarDotsIcon } from './CalendarDotsIcon';
import { WeekStrip, type StripVariant } from './WeekStrip';
import type { WeekBrowse } from './useWeekBrowse';
import { WeekDay } from '@/state/types';
import { colors, screenPadding } from '@/theme';

interface TodayHeaderProps {
  variant: StripVariant;
  week: WeekDay[];
  weekLabel: string;
  /** Tapping the bell surfaces the coach check-in. */
  onBell?: () => void;
  /** A dot on the bell: the missed-runs check-in is due. */
  badge?: boolean;
  /** Week ring fill, 0–1. */
  progress: number;
  /** Lets the strip swipe through the plan's weeks and its days be tapped; without it, `week` only. */
  browse?: WeekBrowse | null;
}

/** Elevated header: profile/bell, week ring + label, calendar icon, week strip. */
export function TodayHeader({ variant, week, weekLabel, onBell, badge, progress, browse }: TodayHeaderProps) {
  const paddingTop = useHeaderTopPadding(8);
  const clearance = useTopRightClearance();
  const paused = variant === 'paused';
  const completed = variant === 'completed';
  // The label and ring follow the week showing.
  const shown = browse?.weeks[browse.index];

  return (
    <View style={[styles.header, { paddingTop }]}>
      <View style={[styles.topRow, clearance]}>
        <View style={styles.leftIcons}>
          <User size={24} color={colors.text} strokeWidth={1.7} />
          {!completed && (
            <Pressable
              hitSlop={10}
              onPress={onBell}
              accessibilityLabel={badge ? 'Coach notifications, check-in waiting' : 'Coach notifications'}
            >
              <Bell size={22} color={colors.text} strokeWidth={1.7} />
              {badge && <View style={styles.badge} />}
            </Pressable>
          )}
        </View>

        {paused ? (
          <View style={styles.centerLabel}>
            <Pause size={16} color={colors.gold} fill={colors.gold} strokeWidth={0} />
            <Text variant="cardTitle" weight="700" color="textSecondary" style={styles.weekText}>
              Paused
            </Text>
          </View>
        ) : (
          <View style={styles.centerLabel}>
            <ProgressRing
              size={28}
              strokeWidth={4}
              progress={shown?.progress ?? progress}
              color={completed ? colors.accentGreen : colors.accentCyan}
              trackColor={colors.stroke}
            />
            <Text variant="cardTitle" weight="700" style={styles.weekText}>
              {shown?.label ?? weekLabel}
            </Text>
            {!completed && <ChevronDown size={13} color={colors.textSecondary} strokeWidth={2.4} />}
          </View>
        )}

        <CalendarDotsIcon muted={paused} />
      </View>

      <View style={[styles.weekStrip, clearance, paused && styles.dimmed]}>
        <WeekStrip week={week} variant={variant} browse={browse} />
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
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  leftIcons: { flexDirection: 'row', gap: 18, alignItems: 'center' },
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
  weekStrip: { marginTop: 16 },
  dimmed: { opacity: 0.45 },
});
