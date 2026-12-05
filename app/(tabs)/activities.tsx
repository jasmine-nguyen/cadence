import React, { useState } from 'react';
import { View, Pressable, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Text, ScreenScroll, StatTile, ServerLoadState, ErrorBanner, SERVER_ERROR } from '@/components';
import { RunFigure, RefreshCw } from '@/components/icons';
import { TabHeader } from '@/features/TabHeader';
import { ActivityRow } from '@/features/activities/ActivityRow';
import { fetchActivities } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { reloadFailed, serverLoadState } from '@/api/serverLoadState';
import { centredColumn, colors, contentWidth, radius as radii, screenPadding } from '@/theme';

/** Activities — completed-run history from the server · list / empty / error (detail is a pushed route). */
export default function Activities() {
  const router = useRouter();
  const insets = useSafeAreaInsets();
  const result = useServerData(fetchActivities);
  const { data } = result;
  const [showEmpty, setShowEmpty] = useState(false);

  const state = showEmpty ? 'empty' : serverLoadState(result, (d) => d.months.length === 0);

  return (
    <View style={styles.root}>
      {state !== 'ready' || !data ? (
        // `data` is set whenever the state is ready; the `!data` check only narrows its type.
        <>
          <TabHeader title="Activities" columnWidth={contentWidth.page} />
          <ServerLoadState
            state={state === 'ready' ? 'loading' : state}
            onRetry={result.reload}
            empty={{
              icon: (
                <View style={styles.emptyTile}>
                  <RunFigure size={46} color={colors.accentGreen} strokeWidth={1.5} />
                </View>
              ),
              title: 'No runs yet',
              message: 'Your completed sessions will show up here — with distance, pace and how each one felt.',
              action: { label: "Go to today's workout", onPress: () => router.push('/(tabs)') },
            }}
          />
        </>
      ) : (
        <>
          {/* No filter icon: the design never draws the filter, and a few runs a month don't need one. */}
          <TabHeader title="Activities" columnWidth={contentWidth.page}>
            <View style={styles.summary}>
              <StatTile value={`${data.summary.runs}`} label="runs" />
              <StatTile value={data.summary.totalDistance} suffix={` ${data.units}`} label="total" />
              <StatTile value={data.summary.movingTime} suffix=" h" label="moving" />
            </View>
          </TabHeader>

          <ScreenScroll contentContainerStyle={[styles.body, { paddingBottom: 100 + insets.bottom }]}>
            {reloadFailed(result) ? (
              <ErrorBanner {...SERVER_ERROR} onRetry={result.reload} style={styles.reloadBanner} />
            ) : null}
            {data.months.map((month) => (
              <View key={month.label} style={styles.monthGroup}>
                <Text variant="overline" color="textMuted" style={styles.month}>
                  {month.label}
                </Text>
                <View style={styles.list}>
                  {month.activities.map((a) => (
                    <ActivityRow key={a.id} activity={a} units={data.units} onPress={() => router.push(`/activity/${a.id}`)} />
                  ))}
                </View>
              </View>
            ))}
          </ScreenScroll>
        </>
      )}

      {__DEV__ && (
        <Pressable style={styles.devPill} onPress={() => setShowEmpty((v) => !v)}>
          <RefreshCw size={13} color={colors.textSecondary} strokeWidth={2} />
          <Text variant="meta" weight="600" color="textSecondary">
            {state === 'empty' ? 'empty' : 'list'}
          </Text>
        </Pressable>
      )}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  summary: { flexDirection: 'row', gap: 20, marginTop: 14 },
  body: { paddingHorizontal: screenPadding.content, paddingTop: 16, ...centredColumn(contentWidth.page) },
  reloadBanner: { marginBottom: 22 },
  monthGroup: { marginBottom: 22 },
  month: { letterSpacing: 0.4, marginBottom: 10 },
  list: { gap: 10 },
  emptyTile: {
    width: 96,
    height: 96,
    borderRadius: 28,
    backgroundColor: colors.cardInset,
    alignItems: 'center',
    justifyContent: 'center',
  },
  devPill: {
    position: 'absolute',
    right: 10,
    top: 130,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    backgroundColor: colors.cardInset,
    borderWidth: 1,
    borderColor: colors.stroke,
    borderRadius: radii.chip,
    paddingVertical: 6,
    paddingHorizontal: 11,
    opacity: 0.9,
  },
});
