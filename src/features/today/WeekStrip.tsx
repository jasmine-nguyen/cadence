import React, { useEffect, useRef, useState } from 'react';
import { Pressable, ScrollView, StyleSheet, View } from 'react-native';
import { ScreenScroll, Text } from '@/components';
import { longDayMonth } from '@/state/dates';
import { WeekDay } from '@/state/types';
import { colors } from '@/theme';
import type { WeekBrowse } from './useWeekBrowse';

export type StripVariant = 'planned' | 'paused' | 'completed';

/** Done is green whatever it was; still to do is cyan for a run, gold for strength. */
function dotColor({ dot, dotFor }: WeekDay): string | undefined {
  if (!dot) return undefined;
  if (dot === 'done') return colors.accentGreen;
  return dotFor === 'strength' ? colors.gold : colors.accentCyan;
}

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
  return (
    <View onLayout={(e) => setWidth(e.nativeEvent.layout.width)}>
      {browse && width ? (
        // Keyed by width: folding starts a new pager on the same week (`browse` holds it).
        <WeekPager key={width} width={width} variant={variant} browse={browse} />
      ) : (
        <WeekPage days={week} variant={variant} />
      )}
    </View>
  );
}

function WeekPager({ width, variant, browse }: { width: number; variant: StripVariant; browse: WeekBrowse }) {
  const { weeks, index, onIndex, selected, onSelect, canSelect } = browse;
  const scroll = useRef<React.ComponentRef<typeof ScrollView>>(null);
  // Never updated: a new `contentOffset` mid-swipe would jump the strip.
  const [start] = useState({ x: index * width, y: 0 });
  // The page the strip is on, so a swipe's own week change never scrolls it again under her finger.
  const at = useRef(index);
  // Only her own swipe changes the week, not a scroll event from the effect below.
  const swiping = useRef(false);

  useEffect(() => {
    if (at.current === index) return;
    at.current = index;
    swiping.current = false;
    scroll.current?.scrollTo({ x: index * width, animated: false });
  }, [index, width]);

  return (
    <ScreenScroll
      ref={scroll}
      horizontal
      pagingEnabled
      showsHorizontalScrollIndicator={false}
      style={styles.scroll}
      contentOffset={start}
      scrollEventThrottle={16}
      onScrollBeginDrag={() => {
        swiping.current = true;
      }}
      onScroll={(e) => {
        if (!swiping.current) return;
        const page = Math.round(e.nativeEvent.contentOffset.x / width);
        const next = Math.min(Math.max(page, 0), weeks.length - 1);
        if (next === index) return;
        at.current = next;
        onIndex(next);
      }}
    >
      {weeks.map((week) => (
        <View key={week.monday} style={{ width }}>
          <WeekPage
            days={week.days}
            variant={variant}
            selected={selected}
            onSelect={onSelect}
            canSelect={canSelect}
          />
        </View>
      ))}
    </ScreenScroll>
  );
}

type Picking = Partial<Pick<WeekBrowse, 'selected' | 'onSelect' | 'canSelect'>>;

/** One week's days. Memoised: a swipe changes the week showing, not any page. */
const WeekPage = React.memo(function WeekPage({
  days,
  ...rest
}: { days: WeekDay[]; variant: StripVariant } & Picking) {
  return (
    <View style={styles.row}>
      {days.map((day) => (
        <Day key={day.isoDate ?? day.weekday} day={day} {...rest} />
      ))}
    </View>
  );
});

/** The picked day (today unless she tapped another) gets the filled disc; today keeps an outline when it isn't picked. */
function Day({ day, variant, selected: picked, onSelect, canSelect }: { day: WeekDay; variant: StripVariant } & Picking) {
  const paused = variant === 'paused';
  const { isoDate } = day;
  const selected = !paused && (picked ? isoDate === picked : !!day.isToday);
  const pickable = !!isoDate && !!canSelect?.(isoDate);
  return (
    <Pressable
      style={styles.day}
      disabled={!pickable}
      onPress={pickable ? () => onSelect?.(isoDate) : undefined}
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
      <View style={[styles.dot, !paused && { backgroundColor: dotColor(day) }]} />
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
