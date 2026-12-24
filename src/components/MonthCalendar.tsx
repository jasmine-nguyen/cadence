import React, { useState } from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { calendarDay, monthsBetween, monthStart, monthWeeks, monthYear, weekdayDayMonth } from '@/state/dates';
import { colors, radius as radii } from '@/theme';
import { ChevronLeft, ChevronRight } from './icons';
import { Text } from './Text';

const WEEKDAY_LETTERS = ['M', 'T', 'W', 'T', 'F', 'S', 'S'];

interface MonthCalendarProps {
  /** The days that can be picked (ISO, in order, at least one); the others show muted. */
  choices: string[];
  /** The picked day (ISO), whose month shows first; without one, the first choice's month does. */
  value: string | undefined;
  onPick: (date: string) => void;
}

/** A date picker: one month at a time, Monday first, with arrows between the months that hold a day to pick. */
export function MonthCalendar({ choices, value, onPick }: MonthCalendarProps) {
  const months = monthsBetween(choices[0], choices[choices.length - 1]);
  const [shown, setShown] = useState(() => monthStart(value ?? choices[0]));
  // Kept as a month, not an index: a reload can drop the first month from the range.
  const index = Math.max(months.indexOf(shown), 0);
  const grids = months.map((month) => monthWeeks(month));
  // Every month takes the tallest one's rows, so the arrows stay put.
  const rows = Math.max(...grids.map((weeks) => weeks.length));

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
        <Text variant="cardTitle">{monthYear(months[index])}</Text>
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
        {grids[index].map((week, w) => (
          <View key={w} style={styles.week}>
            {week.map((day, i) => {
              if (!day) return <View key={i} style={styles.cell} />;
              const selected = day === value;
              const disabled = !choices.includes(day);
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
