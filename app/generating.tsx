import React, { useCallback, useEffect, useRef } from 'react';
import { View, Animated, Easing, StyleSheet } from 'react-native';
import { useLocalSearchParams, useRouter } from 'expo-router';
import Svg, { Circle } from 'react-native-svg';
import { Button, ErrorBanner, Screen, ScreenScroll, SERVER_ERROR, ServerLoadState, Text } from '@/components';
import { Zap, CheckDisc } from '@/components/icons';
import { SHARED_REFUSALS } from '@/features/refusalMessages';
import { checklistDone, planChecklist, usePlanGeneration } from '@/features/onboarding/planGeneration';
import { useStore } from '@/state/store';
import { colors } from '@/theme';

/** Spinning cyan arc on a track, with a static green lightning glyph centered. */
function GeneratingRing() {
  const spin = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(
      Animated.timing(spin, {
        toValue: 1,
        duration: 2200,
        easing: Easing.linear,
        useNativeDriver: true,
      }),
    );
    loop.start();
    return () => loop.stop();
  }, [spin]);

  const rotate = spin.interpolate({ inputRange: [0, 1], outputRange: ['0deg', '360deg'] });

  return (
    <View style={styles.ringWrap}>
      <Animated.View style={{ transform: [{ rotate }] }}>
        <Svg width={120} height={120} viewBox="0 0 120 120">
          <Circle cx={60} cy={60} r={50} fill="none" stroke={colors.cardInset} strokeWidth={6} />
          <Circle
            cx={60}
            cy={60}
            r={50}
            fill="none"
            stroke={colors.accentCyan}
            strokeWidth={6}
            strokeLinecap="round"
            strokeDasharray={314}
            strokeDashoffset={180}
          />
        </Svg>
      </Animated.View>
      <View style={StyleSheet.absoluteFill}>
        <View style={styles.glyphCenter}>
          <Zap size={40} color={colors.accentGreen} strokeWidth={2} />
        </View>
      </View>
    </View>
  );
}

/** In-progress checklist item — pulsing cyan ring. */
function PulseItem({ label }: { label: string }) {
  const pulse = useRef(new Animated.Value(0.35)).current;
  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(pulse, { toValue: 1, duration: 700, useNativeDriver: true }),
        Animated.timing(pulse, { toValue: 0.35, duration: 700, useNativeDriver: true }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [pulse]);

  return (
    <Animated.View style={[styles.checkItem, { opacity: pulse }]}>
      <View style={styles.ringOutline} />
      <Text variant="body" weight="500" color="textSecondary">
        {label}
      </Text>
    </Animated.View>
  );
}

/** Onboarding · Generating — follows the server's plan build, then opens Today. */
export default function Generating() {
  const router = useRouter();
  const { onboarding, activateNewPlan, loadToday } = useStore();
  // Set by onboarding step 4 when Speediance isn't connected: the build asks for no strength days.
  const { runsOnly } = useLocalSearchParams<{ runsOnly?: string }>();
  const { state, step, unreachable, watchSynced, retry } = usePlanGeneration(runsOnly === '1');
  const goal = onboarding.goal.type ?? '5k';
  const runDays = onboarding.goal.runDaysPerWeek ?? 4;
  const steps = planChecklist(runDays, watchSynced);
  // The plan saved but COROS failed: hold here so she can read the 10pm note.
  const notSynced = state === 'done' && watchSynced === false;
  // Number of completed steps; the next one is "active".
  const done = state === 'starting' ? 0 : checklistDone(step, state === 'done' ? 'done' : 'running');
  const activated = useRef(false);

  // First run: (tabs) isn't in the stack yet, so this replaces Generating. Next plan: pops back
  // to the existing (tabs), clearing the Plan · Finished modal and onboarding pushed on top of it.
  const opening = useRef(false);
  const openToday = useCallback(async () => {
    if (opening.current) return; // a double tap on Go to Today
    opening.current = true;
    try {
      await loadToday();
      router.dismissTo('/(tabs)');
    } finally {
      opening.current = false;
    }
  }, [loadToday, router]);

  useEffect(() => {
    if (state !== 'done') return;
    if (!activated.current) {
      // Keeps the seeded tab parts in step until they read the real plan (CAD-48).
      activateNewPlan(goal);
      activated.current = true;
    }
    if (!notSynced) void openToday();
  }, [state, notSynced, activateNewPlan, openToday, goal]);

  if (
    state === 'planExists' ||
    state === 'accountsMissing' ||
    state === 'checkInRunning' ||
    state === 'paceChangeRunning'
  ) {
    return (
      <Screen>
        <ServerLoadState
          state="empty"
          empty={
            state === 'planExists'
              ? {
                  title: 'You already have a plan',
                  message: 'Cadence builds one plan at a time. Your current plan is on Today.',
                  action: { label: 'Go to Today', onPress: () => void openToday() },
                }
              : state === 'checkInRunning' || state === 'paceChangeRunning'
              ? {
                  ...SHARED_REFUSALS[state],
                  action: { label: 'Try again', onPress: () => void retry() },
                }
              : {
                  title: 'Connect your accounts first',
                  message: 'Cadence needs your COROS login (and Speediance for strength days) before it builds your plan.',
                  action: { label: 'Connect accounts', onPress: () => router.replace('/onboarding/accounts') },
                }
          }
        />
      </Screen>
    );
  }

  return (
    <Screen>
      <ScreenScroll centered contentContainerStyle={styles.center}>
        {state === 'failed' ? (
          <View style={styles.banner}>
            <ErrorBanner
              {...(unreachable
                ? SERVER_ERROR
                : {
                    title: "Couldn't build your plan",
                    message: 'Nothing was changed. Try again in a moment.',
                    retryLabel: 'Try again',
                  })}
              onRetry={() => void retry()}
            />
            {/* A first build has no screen underneath: Today's 'Create your plan' reopens onboarding. */}
            <Button label="Go to Today" variant="outline" onPress={() => void openToday()} full style={styles.leave} />
          </View>
        ) : notSynced ? null : (
          <GeneratingRing />
        )}
        <Text variant="h1" center style={styles.title}>
          {notSynced ? 'Your plan is ready' : 'Building your plan'}
        </Text>
        <Text variant="body" color="textSecondary" center style={styles.subtitle}>
          Shaping your plan around your goal and background.
        </Text>

        <View style={styles.checklist}>
          {steps.map((label, i) => {
            if (notSynced && i === steps.length - 1) {
              return (
                <View key={label} style={styles.checkItem}>
                  <View style={styles.ringMuted} />
                  <Text variant="body" weight="500" color="textSecondary">
                    {label}
                  </Text>
                </View>
              );
            }
            if (i < done) {
              return (
                <View key={label} style={styles.checkItem}>
                  <CheckDisc size={22} color={colors.accentGreen} />
                  <Text variant="body" weight="500">
                    {label}
                  </Text>
                </View>
              );
            }
            if (i === done && state !== 'failed') {
              return <PulseItem key={label} label={label} />;
            }
            return (
              <View key={label} style={[styles.checkItem, styles.pending]}>
                <View style={styles.ringMuted} />
                <Text variant="body" weight="500" color="textMuted">
                  {label}
                </Text>
              </View>
            );
          })}
        </View>
        {notSynced && <Button label="Go to Today" onPress={() => void openToday()} full style={styles.goToday} />}
      </ScreenScroll>
    </Screen>
  );
}

const styles = StyleSheet.create({
  center: {
    alignItems: 'center',
    paddingHorizontal: 40,
    paddingBottom: 80,
  },
  ringWrap: { width: 120, height: 120, marginBottom: 40 },
  banner: { alignSelf: 'stretch', marginBottom: 40 },
  glyphCenter: { flex: 1, alignItems: 'center', justifyContent: 'center' },
  title: { marginBottom: 12 },
  subtitle: { marginBottom: 40 },
  checklist: { alignSelf: 'stretch', gap: 16 },
  checkItem: { flexDirection: 'row', alignItems: 'center', gap: 13 },
  goToday: { marginTop: 40 },
  leave: { marginTop: 16 },
  pending: { opacity: 0.4 },
  ringOutline: {
    width: 22,
    height: 22,
    borderRadius: 11,
    borderWidth: 2.4,
    borderColor: colors.accentCyan,
  },
  ringMuted: {
    width: 22,
    height: 22,
    borderRadius: 11,
    borderWidth: 2.4,
    borderColor: colors.textMuted,
  },
});
