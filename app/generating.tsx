import React, { useCallback, useEffect, useRef } from 'react';
import { View, Animated, Easing, StyleSheet } from 'react-native';
import { useRouter } from 'expo-router';
import Svg, { Circle } from 'react-native-svg';
import { Screen, SERVER_ERROR, ServerLoadState, Text } from '@/components';
import { Zap, CheckDisc } from '@/components/icons';
import { checklistDone, usePlanGeneration } from '@/features/onboarding/planGeneration';
import { SyncErrorBanner } from '@/features/today/TodayBlocks';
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
  const { state, step, unreachable, retry } = usePlanGeneration();
  const goal = onboarding.goal.type ?? '5k';
  const runDays = onboarding.goal.runDaysPerWeek ?? 4;
  const steps = [
    'Analysing your running background',
    'Setting easy paces for you',
    `Scheduling around your ${runDays} days`,
    'Syncing to your COROS watch',
  ];
  // Number of completed steps; the next one is "active".
  const done = state === 'starting' ? 0 : checklistDone(step, state === 'done' ? 'done' : 'running');

  // First run: (tabs) isn't in the stack yet, so this replaces Generating. Next plan: pops back
  // to the existing (tabs), clearing the Plan · Finished modal and onboarding pushed on top of it.
  const openToday = useCallback(async () => {
    await loadToday();
    router.dismissTo('/(tabs)');
  }, [loadToday, router]);

  useEffect(() => {
    if (state !== 'done') return;
    // Keeps the seeded tab parts in step until they read the real plan (CAD-48).
    activateNewPlan(goal, runDays, 0);
    void openToday();
  }, [state, activateNewPlan, openToday, goal, runDays]);

  if (state === 'planExists') {
    return (
      <Screen>
        <ServerLoadState
          state="empty"
          empty={{
            title: 'You already have a plan',
            message: 'Cadence builds one plan at a time. Your current plan is on Today.',
            action: { label: 'Go to Today', onPress: () => void openToday() },
          }}
        />
      </Screen>
    );
  }

  return (
    <Screen>
      <View style={styles.center}>
        {state === 'failed' ? (
          <View style={styles.banner}>
            <SyncErrorBanner
              {...(unreachable
                ? SERVER_ERROR
                : {
                    title: "Couldn't build your plan",
                    message: 'Nothing was changed. Try again in a moment.',
                    retryLabel: 'Try again',
                  })}
              onRetry={() => void retry()}
            />
          </View>
        ) : (
          <GeneratingRing />
        )}
        <Text variant="h1" center style={styles.title}>
          Building your plan
        </Text>
        <Text variant="body" color="textSecondary" center style={styles.subtitle}>
          Shaping 4 weeks of walk-run around your goal and background.
        </Text>

        <View style={styles.checklist}>
          {steps.map((label, i) => {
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
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  center: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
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
