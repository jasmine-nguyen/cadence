import React from 'react';
import { View, StyleSheet } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';
import { Columns, ScreenScroll, ServerLoadState, ErrorBanner, SERVER_ERROR } from '@/components';
import { TabHeader } from '@/features/TabHeader';
import {
  ConsistencyCard,
  ConsistencyBuildingCard,
  VolumeEasyRow,
  RecoveryCard,
  BuildingBanner,
  LockedCard,
  ShoeCard,
  BenchmarkCard,
} from '@/features/insights/MetricCards';
import { StrengthCard } from '@/features/insights/StrengthCard';
import { fetchInsights } from '@/api/server';
import { useServerData } from '@/api/useServerData';
import { reloadFailed, serverLoadState } from '@/api/serverLoadState';
import { benchmarkCard, consistencyCard, shoeCard, volumeBars, volumeDelta } from '@/state/insights';
import { distanceValue } from '@/state/units';
import { useStore } from '@/state/store';
import { colors, screenPadding } from '@/theme';

/** Space between cards: the body's and each column's, so the stacked layout keeps one even gap. */
const CARD_GAP = 12;

/** Insights — calm metrics from the server; each card is locked until its data is ready. */
export default function Insights() {
  const insets = useSafeAreaInsets();
  const { settings } = useStore();
  const result = useServerData(fetchInsights);
  const { data } = result;
  const state = serverLoadState(result);

  if (state !== 'ready' || !data) {
    // `data` is set whenever the state is ready; the `!data` check only narrows its type.
    return (
      <View style={styles.root}>
        <TabHeader title="Insights" right="This week" />
        <ServerLoadState state={state === 'ready' ? 'loading' : state} onRetry={result.reload} />
      </View>
    );
  }

  const { consistency, weeklyVolume, easyEffort, recovery, benchmark, shoe, strength } = data;
  const card = consistencyCard(consistency);
  return (
    <View style={styles.root}>
      <TabHeader title="Insights" right="This week" />

      <ScreenScroll contentContainerStyle={[styles.body, { paddingBottom: 100 + insets.bottom }]}>
        {reloadFailed(result) ? <ErrorBanner {...SERVER_ERROR} onRetry={result.reload} /> : null}
        {!weeklyVolume.dataReady || !recovery.dataReady ? <BuildingBanner /> : null}

        <Columns
          gap={CARD_GAP}
          main={
            <>
              {!consistency.dataReady ? (
                <LockedCard title="Consistency" note="Starts with your first plan" />
              ) : card === 'none' ? (
                <LockedCard title="Consistency" note="No runs planned this week" />
              ) : card === 'first' ? (
                <ConsistencyBuildingCard data={consistency} />
              ) : (
                <ConsistencyCard data={consistency} />
              )}

              <VolumeEasyRow
                volume={
                  weeklyVolume.dataReady
                    ? {
                        value: distanceValue(weeklyVolume.km, settings.units),
                        unit: settings.units,
                        delta: volumeDelta(weeklyVolume.km, weeklyVolume.deltaPct),
                        bars: volumeBars(weeklyVolume.weeks),
                      }
                    : null
                }
                easy={easyEffort}
              />
            </>
          }
          side={
            <>
              {recovery.dataReady ? (
                <RecoveryCard data={recovery} />
              ) : (
                <LockedCard title="Recovery readiness" note="Needs 3 nights of COROS data" />
              )}
              {benchmark.dataReady ? (
                <BenchmarkCard data={benchmarkCard(benchmark, settings.units)} />
              ) : (
                <LockedCard title="5-min benchmark" note="Unlocks after your first benchmark run" />
              )}
              {strength?.dataReady ? (
                <StrengthCard data={strength} />
              ) : (
                <LockedCard title="Strength" note="Shows after your first strength session on the Gym Monster" />
              )}
              {shoe.dataReady ? (
                <ShoeCard name={shoe.name} view={shoeCard(shoe.km, settings.shoeThresholdKm, settings.units)} />
              ) : (
                <LockedCard title="Shoe mileage" note="Add your shoes in Settings" />
              )}
            </>
          }
        />
      </ScreenScroll>
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: colors.bg },
  body: { paddingHorizontal: screenPadding.content, paddingTop: 16, gap: CARD_GAP },
});
