import React from 'react';
import { View, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import {
  Text,
  BackButton,
  Button,
  ScreenScroll,
  HeroGradient,
  ServerLoadState,
  ErrorBanner,
  SERVER_ERROR,
  useHeaderTopPadding,
  useTopRightClearance,
} from '@/components';
import { Check } from '@/components/icons';
import { fetchActivity } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { reloadFailed, serverLoadState } from '@/api/serverLoadState';
import { Activity, Split } from '@/state/types';
import { centredColumn, colors, contentWidth, radius as radii, screenPadding } from '@/theme';

const GRADIENT_HEIGHT = 230;

const FELT_LABEL: Record<NonNullable<Activity['felt']>, string> = {
  easy: 'Felt easy',
  just_right: 'Felt just right',
  hard: 'Felt hard',
};

/** Activity detail — stats grid + felt tag + splits, from the server. */
export default function ActivityDetail() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const paddingTop = useHeaderTopPadding(8);
  const clearance = useTopRightClearance();
  const result = useServerData(() => fetchActivity(id));
  const activity = result.data;
  const state = serverLoadState(result);

  if (state !== 'ready' || !activity) {
    return (
      <View style={[styles.root, { paddingTop }]}>
        <View style={styles.topBar}>
          <BackButton color={colors.text} />
        </View>
        <ServerLoadState state={state === 'ready' ? 'loading' : state} onRetry={result.reload} />
      </View>
    );
  }

  const feltIsHard = activity.felt === 'hard';
  const feltColor = feltIsHard ? colors.gold : colors.accentGreen;

  return (
    <View style={styles.root}>
      <ScreenScroll contentContainerStyle={{ paddingTop, paddingBottom: 40 + insets.bottom }}>
        <HeroGradient height={GRADIENT_HEIGHT} />
        <View style={styles.column}>
          <View style={styles.topBar}>
            <BackButton color={colors.text} />
          </View>

          {reloadFailed(result) ? (
            <ErrorBanner {...SERVER_ERROR} onRetry={result.reload} style={styles.reloadBanner} />
          ) : null}

          <View style={[styles.titleBlock, clearance]}>
            <Text variant="overline" weight="700" color="textSecondary" style={styles.date}>
              {activity.dateLabel.toUpperCase()}
            </Text>
            <Text variant="h1" style={styles.title}>
              {activity.title}
            </Text>
            {activity.felt ? (
              <View style={[styles.feltTag, { backgroundColor: feltIsHard ? 'rgba(224,175,104,0.15)' : 'rgba(158,206,106,0.15)' }]}>
                <Check size={14} color={feltColor} strokeWidth={2} />
                <Text variant="meta" weight="600" style={{ color: feltColor }}>
                  {FELT_LABEL[activity.felt]}
                </Text>
              </View>
            ) : null}
          </View>

          <View style={styles.statsCard}>
            <StatCell label="Distance" value={activity.distance} />
            <StatCell label="Moving time" value={activity.movingTime} />
            <StatCell label="Avg pace" value={activity.avgPace} unit={`/${activity.units}`} />
            <StatCell label="Avg heart rate" value={activity.avgHr} unit="bpm" />
          </View>

          {activity.splits.length > 0 ? (
            <View style={styles.splitsCard}>
              <Text variant="bodySmall" weight="600" style={styles.splitsTitle}>
                Splits
              </Text>
              <View style={styles.splits}>
                {activity.splits.map((s, i) => (
                  <SplitRow key={i} split={s} />
                ))}
              </View>
            </View>
          ) : null}

          {/* Today offers this only on the run's own evening; pain often shows up the next day. A walk from the
              watch gets no feedback (the server refuses it). */}
          {activity.type === 'walk' ? null : (
            <Button
              label={activity.felt ? 'Change how it felt' : 'How did it feel?'}
              variant="secondary"
              onPress={() =>
                router.push({
                  pathname: '/feedback',
                  params: {
                    workoutId: activity.id,
                    ...(activity.felt ? { felt: activity.felt } : {}),
                    ...(activity.note ? { note: activity.note } : {}),
                    ...(activity.hurts ? { hurts: '1' } : {}),
                  },
                })
              }
              style={styles.feedbackButton}
            />
          )}
        </View>
      </ScreenScroll>
    </View>
  );
}

function StatCell({ label, value, unit }: { label: string; value: string; unit?: string }) {
  return (
    <View style={styles.statCell}>
      <Text variant="meta" color="textSecondary">
        {label}
      </Text>
      <Text variant="h2" weight="700" style={styles.statValue}>
        {value}
        {unit ? (
          <Text variant="meta" color="textMuted">{` ${unit}`}</Text>
        ) : null}
      </Text>
    </View>
  );
}

function SplitRow({ split }: { split: Split }) {
  return (
    <View style={styles.splitRow}>
      <Text variant="meta" weight="600" color="textSecondary" style={styles.splitLabel}>
        {split.label}
      </Text>
      <View style={styles.splitTrack}>
        <View
          style={[
            styles.splitFill,
            { width: `${split.ratio * 100}%`, backgroundColor: split.partial ? colors.accentCyan : colors.accentGreen },
          ]}
        />
      </View>
      <Text variant="meta" weight="600" style={styles.splitTime}>
        {split.time}
      </Text>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  // The page's content: full width on a phone, a centred column on the Duo's inner screen (the shading stays full width).
  column: centredColumn(contentWidth.page),
  topBar: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingHorizontal: 22,
    paddingTop: 12,
  },
  reloadBanner: { marginHorizontal: screenPadding.content, marginTop: 16 },
  titleBlock: { paddingHorizontal: 22, paddingTop: 22 },
  date: { letterSpacing: 0.4 },
  title: { marginTop: 8, marginBottom: 6 },
  feltTag: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    alignSelf: 'flex-start',
    borderRadius: 8,
    paddingVertical: 5,
    paddingHorizontal: 10,
  },
  statsCard: {
    marginHorizontal: screenPadding.content,
    marginTop: 22,
    backgroundColor: colors.card,
    borderRadius: 18,
    paddingVertical: 12,
    paddingHorizontal: 20,
    flexDirection: 'row',
    flexWrap: 'wrap',
  },
  statCell: { width: '50%', paddingVertical: 6 },
  statValue: { marginTop: 2 },
  splitsCard: {
    marginHorizontal: screenPadding.content,
    marginTop: 14,
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 16,
    paddingHorizontal: 18,
  },
  feedbackButton: { marginHorizontal: screenPadding.content, marginTop: 14 },
  splitsTitle: { marginBottom: 14 },
  splits: { gap: 11 },
  splitRow: { flexDirection: 'row', alignItems: 'center', gap: 11 },
  splitLabel: { width: 24 },
  splitTrack: { flex: 1, height: 9, borderRadius: 5, backgroundColor: colors.stroke, overflow: 'hidden' },
  splitFill: { height: '100%', borderRadius: 5 },
  splitTime: { width: 52, textAlign: 'right' },
});
