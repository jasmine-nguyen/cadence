import React, { useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { calendarDay, MONTH_NAMES, monthsBetween, monthWeeks, weekdayDayMonth } from '@/state/dates';
import { colors, radius as radii } from '@/theme';
import { ChevronLeft, ChevronRight } from './icons';
import { Text } from './Text';

const WEEKDAY_LETTERS = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];

interface MonthCalendarProps {
  /** The days that can be picked (ISO), both included; the others show muted. */
  earliest: string;
  latest: string;
  /** The picked day (ISO); its month shows first. */
  value: string;
  onPick: (date: string) => void;
}

/** A date picker: one month at a time, Monday first, with arrows between the months that hold a day to pick. */
export function MonthCalendar({ earliest, latest, value, onPick }: MonthCalendarProps) {
  const months = monthsBetween(earliest, latest);
  const [shown, setShown] = useState(value);
  // Kept as a day, not an index: a reload can drop the first month from the range.
  const index = Math.max(months.findIndex((month) => month.slice(0, 7) === shown.slice(0, 7)), 0);
  const month = months[index];
  const firstDay = calendarDay(month);
  // Every month takes the tallest one's rows, so the arrows stay put.
  const rows = Math.max(...months.map((m) => monthWeeks(m).length));

  const arrow = (label: string, Icon: typeof ChevronLeft, target: string | undefined) => (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityState={{ disabled: !target }}
      disabled={!target}
      onPress={() => target && setShown(target)}
      style={({ pressed }) => [styles.arrow, !target && styles.arrowOff, pressed && styles.pressed]}
    >
      <Icon size={22} color={colors.accentCyan} strokeWidth={2.2} />
    </Pressable>
  );

  return (
    <View>
      <View style={styles.header}>
        {arrow('Previous month', ChevronLeft, months[index - 1])}
        <Text variant="cardTitle">{`${MONTH_NAMES[firstDay.getMonth()]} ${firstDay.getFullYear()}`}</Text>
        {arrow('Next month', ChevronRight, months[index + 1])}
      </View>
      <View style={styles.week}>
        {WEEKDAY_LETTERS.map((letter, i) => (
          <Text key={i} variant="meta" weight="600" color="textMuted" center style={styles.weekday}>
            {letter}
          </Text>
        ))}
      </View>
      <View style={{ minHeight: rows * CELL_HEIGHT }}>
        {monthWeeks(month).map((week, w) => (
          <View key={w} style={styles.week}>
            {week.map((day, i) => {
              if (!day) return <View key={i} style={styles.cell} />;
              const selected = day === value;
              const disabled = day < earliest || day > latest;
              return (
                <Pressable
                  key={day}
                  accessibilityRole="button"
                  accessibilityLabel={weekdayDayMonth(day)}
                  accessibilityState={{ selected, disabled }}
                  disabled={disabled}
                  onPress={() => onPick(day)}
                  style={({ pressed }) => [styles.cell, pressed && styles.pressed]}
                >
                  <View style={[styles.day, selected && styles.daySelected]}>
                    <Text
                      variant="body"
                      weight={selected ? '700' : disabled ? '400' : '600'}
                      color={selected ? 'onAccent' : disabled ? 'textMuted' : 'text'}
                    >
                      {String(calendarDay(day).getDate())}
                    </Text>
                  </View>
                </Pressable>
              );
            })}
          </View>
        ))}
      </View>
    </View>
  );
}

const CELL_HEIGHT = 44;
const DAY_SIZE = 40;

const styles = StyleSheet.create({
  header: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 6 },
  arrow: { width: 44, height: 44, alignItems: 'center', justifyContent: 'center' },
  arrowOff: { opacity: 0.25 },
  week: { flexDirection: 'row' },
  weekday: { flex: 1, paddingBottom: 6 },
  cell: { flex: 1, height: CELL_HEIGHT, alignItems: 'center', justifyContent: 'center' },
  day: { width: DAY_SIZE, height: DAY_SIZE, borderRadius: radii.full, alignItems: 'center', justifyContent: 'center' },
  daySelected: { backgroundColor: colors.accentCyan },
  pressed: { opacity: 0.7 },
});
