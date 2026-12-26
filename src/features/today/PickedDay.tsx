import React from 'react';
import { Pressable, StyleSheet, View } from 'react-native';
import { Button, ScreenScroll, Text } from '@/components';
import { DayRow } from '@/features/plan/DayRow';
import { dayTap, DayTap } from '@/features/plan/dayTap';
import { longDayMonth } from '@/state/dates';
import { PlanDay } from '@/state/types';
import { centredColumn, contentWidth, screenPadding } from '@/theme';

/** The day she tapped in Today's week strip: Plan's row for it, which opens what Plan's row opens, and a way back. */
export function PickedDay({
  day,
  bottomPadding,
  onOpen,
  onBack,
}: {
  day: PlanDay;
  bottomPadding: number;
  onOpen: (tap: DayTap) => void;
  onBack: () => void;
}) {
  const tap = dayTap(day);
  return (
    <ScreenScroll contentContainerStyle={[styles.body, { paddingBottom: bottomPadding }]}>
      <Text variant="h2" style={styles.title}>
        {day.isoDate ? longDayMonth(day.isoDate) : ''}
      </Text>
      <Pressable
        disabled={!tap}
        onPress={tap ? () => onOpen(tap) : undefined}
        accessibilityRole={tap ? 'button' : undefined}
        style={({ pressed }) => pressed && styles.pressed}
      >
        <View pointerEvents="none">
          <DayRow day={day} />
        </View>
      </Pressable>
      <Button label="Back to today" variant="outline" onPress={onBack} style={styles.back} />
    </ScreenScroll>
  );
}

const styles = StyleSheet.create({
  body: { paddingHorizontal: screenPadding.content, ...centredColumn(contentWidth.page) },
  title: { marginTop: 20, marginBottom: 13 },
  pressed: { opacity: 0.85 },
  back: { marginTop: 20 },
});
