import React, { useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { ScreenScroll, Text } from '@/components';
import { longDayMonth } from '@/state/dates';
import { WeekDay } from '@/state/types';
import { colors } from '@/theme';
import type { WeekBrowse } from './useWeekBrowse';

export type StripVariant = 'planned' | 'paused' | 'completed';

const dotColor: Record<NonNullable<WeekDay['dot']>, string> = {
  done: colors.accentGreen,
  scheduled: colors.accentGreen,
  today: colors.accentCyan,
};

/** Mon–Sun with a dot under each day. With `browse` it swipes a week at a time and a tap picks a day; else `week` only. */
export function WeekStrip({
  week,
  variant,
  browse,
}: {
  week: WeekDay[];
  variant: StripVariant;
  browse?: WeekBrowse | null;
}) {
  const [width, setWidth] = useState(0);
  const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null);
  // Only her own swipe changes the week: a scroll event from a resize (folding) or from the effect below doesn't.
  const swiping = useRef(false);
  // Where the strip already is, so a swipe's own week change never scrolls it again under her finger.
  const at = useRef<string | null>(null);

  const index = browse?.index ?? 0;
  const position = `${width}:${index}`;
  // Where the strip starts, so it doesn't flash week 1. Never updated: a new `contentOffset` mid-swipe would jump it.
  const start = useRef<{ x: number; y: number } | null>(null);
  if (browse && width && !start.current) start.current = { x: index * width, y: 0 };
  useEffect(() => {
    if (!browse) at.current = null; // the scroller is gone (paused): a new one starts over
    if (!browse || !width || at.current === position) return;
    at.current = position;
    swiping.current = false;
    scroll.current?.scrollTo({ x: index * width, animated: false });
  }, [browse, width, index, position]);

  const row = (days: WeekDay[]) =>
    days.map((day) => <Day key={day.isoDate ?? day.weekday} day={day} variant={variant} browse={browse} />);

  return (
    <View onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
      {browse && width ? (
        <ScreenScroll
          ref={scroll}
          horizontal
          pagingEnabled
          showsHorizontalScrollIndicator={false}
          style={styles.scroll}
          contentOffset={start.current ?? undefined}
          scrollEventThrottle={16}
          onScrollBeginDrag={() => {
            swiping.current = true;
          }}
          onScroll={(e) => {
            if (!swiping.current) return;
            const last = browse.weeks.length - 1;
            const next = Math.min(Math.max(Math.round(e.nativeEvent.contentOffset.x / width), 0), last);
            if (next === index) return;
            at.current = `${width}:${next}`;
            browse.onIndex(next);
          }}
        >
          {browse.weeks.map((w) => (
            <View key={w.monday} style={[styles.row, { width }]}>
              {row(w.days)}
            </View>
          ))}
        </ScreenScroll>
      ) : (
        <View style={styles.row}>{row(week)}</View>
      )}
    </View>
  );
}

/** The picked day (today unless she tapped another) gets the filled disc; today keeps an outline when it isn't picked. */
function Day({ day, variant, browse }: { day: WeekDay; variant: StripVariant; browse?: WeekBrowse | null }) {
  const paused = variant === 'paused';
  const { isoDate } = day;
  const selected = !paused && (browse ? isoDate === browse.selected : !!day.isToday);
  const pickable = !!browse && !!isoDate && browse.canSelect(isoDate);
  return (
    <Pressable
      style={styles.day}
      disabled={!pickable}
      onPress={pickable ? () => browse.onSelect(isoDate) : undefined}
      accessibilityRole={pickable ? 'button' : undefined}
      accessibilityLabel={isoDate ? longDayMonth(isoDate) : undefined}
      accessibilityState={{ selected }}
    >
      <Text variant="overline" color="textMuted" style={styles.weekday}>
        {day.weekday}
      </Text>
      <View
        style={[
          styles.date,
          selected && styles.disc,
          selected && day.isToday && variant === 'completed' && styles.discGreen,
          !selected && day.isToday && styles.outline,
        ]}
      >
        <Text variant="cardTitle" weight={selected ? '700' : '600'} color={selected ? 'onAccent' : 'textSecondary'}>
          {day.date}
        </Text>
      </View>
      <View style={[styles.dot, day.dot && !paused ? { backgroundColor: dotColor[day.dot] } : null]} />
    </Pressable>
  );
}

const styles = StyleSheet.create({
  scroll: { flexGrow: 0 },
  row: { flexDirection: 'row' },
  day: { flex: 1, alignItems: 'center', gap: 9 },
  weekday: { letterSpacing: 0.5 },
  date: { width: 36, height: 36, borderRadius: 18, alignItems: 'center', justifyContent: 'center' },
  disc: { backgroundColor: colors.text },
  discGreen: { backgroundColor: colors.accentGreen },
  outline: { borderWidth: 1.5, borderColor: colors.textMuted },
  dot: { width: 8, height: 8, borderRadius: 3 },
});
