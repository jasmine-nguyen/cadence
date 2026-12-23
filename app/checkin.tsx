import React, { useCallback, useEffect, useRef, useState } from 'react';
import { View, Pressable, StyleSheet, ActivityIndicator } from 'react-native';
import { useRouter } from 'expo-router';
import {
  Text,
  Button,
  SelectRow,
  GradientTile,
  Screen,
  FooterScreen,
  ServerLoadState,
  ErrorBanner,
  useTopRightClearance,
} from '@/components';
import { X, MessageCircle, Check, Trophy } from '@/components/icons';
import {
  CheckInRefusal,
  CheckInRun,
  CheckInWeek,
  dismissCheckIn,
  fetchCheckIn,
  loginRefused,
  ServerError,
  startCheckIn,
} from '@/api/server';
import { usePolling } from '@/features/usePolling';
import { RefusalText, SHARED_REFUSALS, limitRefusal } from '@/features/refusalMessages';
import { useStore } from '@/state/store';
import { dayMonth } from '@/state/dates';
import { CheckinReason } from '@/state/types';
import { colors, radius as radii, screenPadding } from '@/theme';

const REASONS: { value: CheckinReason; label: string }[] = [
  { value: 'busy', label: 'Just been busy' },
  { value: 'low-energy', label: 'Feeling low on energy' },
  { value: 'injury', label: 'A niggle or minor injury' },
];

/** How long the screen waits on the coach before saying to check back later. */
const WAIT_MS = 60_000;

/** One plain line for each reason the server won't start a check-in right now. */
const REFUSALS: Partial<Record<CheckInRefusal, RefusalText>> = {
  adjusted_tonight: SHARED_REFUSALS.adjustedTonight,
  plan_building: SHARED_REFUSALS.planBuilding,
  pace_change_running: SHARED_REFUSALS.paceChangeRunning,
};

/** The screens that are one line and a button. */
const EMPTY_STATES = {
  notDue: {
    title: "You're on track",
    message: "No check-in needed. I'll ask if a couple of runs slip by.",
  },
  failed: {
    title: "Couldn't reshape your week",
    message: 'Nothing was changed. Try again in a moment.',
  },
  slow: {
    title: 'Still working on it',
    message: 'The coach is still reshaping your week. Check back in a few minutes.',
  },
  // Saved, but its before/after summary wasn't.
  updated: {
    title: 'Plan reshaped for you',
    message: 'Your plan was updated. Open the Plan tab to see your week.',
  },
};
type EmptyPhase = keyof typeof EMPTY_STATES;

type Phase =
  | { name: 'loading' }
  | { name: 'error' }
  | { name: 'running' }
  | { name: EmptyPhase }
  | { name: 'prompt'; missed: number }
  | { name: 'refused'; refusal: RefusalText }
  | {
      name: 'done';
      before: CheckInWeek;
      after: CheckInWeek;
      goalShiftDays: number;
      newTargetDate?: string;
    };

const isEmptyPhase = (phase: Phase): phase is { name: EmptyPhase } => phase.name in EMPTY_STATES;

/** "4 runs", "2 easy runs", "rest". */
function weekRuns({ runs, easyRuns }: CheckInWeek): string {
  if (runs === 0) return 'rest';
  return `${runs}${easyRuns === runs ? ' easy' : ''} run${runs === 1 ? '' : 's'}`;
}

/** A finished re-plan's screen: its before/after, or the plain "updated" / "failed" one. */
function finishedPhase(latest: CheckInRun): Phase {
  if (latest.status === 'done' && latest.before && latest.after) {
    return {
      name: 'done',
      before: latest.before,
      after: latest.after,
      goalShiftDays: latest.goalShiftDays ?? 0,
      newTargetDate: latest.newTargetDate,
    };
  }
  return { name: latest.status === 'done' ? 'updated' : 'failed' };
}

/** The ✕ at the top right: a full-screen modal has no other way out. */
function CloseRow({ onPress, disabled, label }: { onPress: () => void; disabled?: boolean; label: string }) {
  const clearance = useTopRightClearance();
  return (
    <View style={[styles.closeRow, clearance]}>
      <Pressable hitSlop={12} onPress={onPress} disabled={disabled} accessibilityLabel={label}>
        <X size={24} color={colors.textSecondary} strokeWidth={2} />
      </Pressable>
    </View>
  );
}

/** Missed-session check-in — prompt (reasons) → the coach reshapes the week → adjusted (before vs after). */
export default function Checkin() {
  const router = useRouter();
  const { signOut } = useStore();
  const [reason, setReason] = useState<CheckinReason>('low-energy');
  const [phase, setPhase] = useState<Phase>({ name: 'loading' });
  const [dismissFailed, setDismissFailed] = useState(false);
  // "Adjust my plan" is waiting for the server to start the check-in.
  const [starting, setStarting] = useState(false);
  // ✕ or "I'm fine" is waiting for the dismissal to save: a second tap mustn't send it again.
  const [dismissing, setDismissing] = useState(false);
  const mounted = useRef(true);
  // This screen started or followed a re-plan: a reload then shows how it ended, not "on track".
  const followed = useRef(false);
  // Numbers each load: only the newest one's reply shows (Try again tapped twice).
  const latestLoad = useRef(0);

  const failed = useCallback(
    async (e: unknown, fallback: Phase) => {
      if (loginRefused(e)) await signOut();
      else if (mounted.current) setPhase(fallback);
    },
    [signOut],
  );

  const load = useCallback(async () => {
    const n = ++latestLoad.current;
    setPhase({ name: 'loading' });
    try {
      const { checkIn, latest } = await fetchCheckIn();
      if (!mounted.current || n !== latestLoad.current) return;
      if (latest?.status === 'running') {
        followed.current = true;
        setPhase({ name: 'running' });
      }
      // Still due means hers never started (or failed): the prompt again, never an older check-in's result.
      else if (followed.current && latest?.status === 'done' && !checkIn?.due) setPhase(finishedPhase(latest));
      else if (checkIn?.due) setPhase({ name: 'prompt', missed: checkIn.missedInARow });
      else setPhase({ name: 'notDue' });
    } catch (e) {
      if (loginRefused(e) || n === latestLoad.current) await failed(e, { name: 'error' });
    }
  }, [failed]);

  useEffect(() => {
    mounted.current = true;
    void load();
    return () => {
      mounted.current = false;
    };
  }, [load]);

  // Follow the coach's re-plan until it's done or failed.
  usePolling(
    phase.name === 'running',
    fetchCheckIn,
    ({ latest }) => {
      if (latest && latest.status !== 'running') setPhase(finishedPhase(latest));
    },
    // Offline or a server error says nothing about the re-plan: Try again reloads and follows it.
    (e) => failed(e, { name: 'error' }),
  );

  useEffect(() => {
    if (phase.name !== 'running') return;
    const timer = setTimeout(() => setPhase({ name: 'slow' }), WAIT_MS);
    return () => clearTimeout(timer);
  }, [phase.name]);

  // Follow the check-in only once the server has saved it: polling sooner could show the previous one as this result.
  const adjust = async () => {
    setStarting(true);
    followed.current = true;
    try {
      await startCheckIn(reason);
      if (mounted.current) setPhase({ name: 'running' });
    } catch (e) {
      const refused = e instanceof ServerError && e.status === 409 ? e : undefined;
      const code = refused?.code as CheckInRefusal | undefined;
      const refusal = (code && REFUSALS[code]) || limitRefusal(code, refused?.availableFrom);
      if (!mounted.current) return;
      if (code === 'running') setPhase({ name: 'running' }); // already reshaping: follow it
      else if (code === 'not_due') setPhase({ name: 'notDue' });
      else if (refusal) setPhase({ name: 'refused', refusal });
      // The reply may be lost after the server started it: Try again reloads and picks it up.
      else await failed(e, { name: 'error' });
    } finally {
      if (mounted.current) setStarting(false);
    }
  };

  // ✕ and "I'm fine" both keep the plan: these misses stop bringing the check-in up.
  const dismiss = async () => {
    if (dismissing) return;
    setDismissing(true);
    setDismissFailed(false);
    try {
      await dismissCheckIn();
    } catch (e) {
      if (mounted.current) setDismissing(false);
      if (loginRefused(e)) await signOut();
      else if (mounted.current) setDismissFailed(true); // not saved: stay, so the badge coming back isn't a surprise
      return;
    }
    router.back();
  };

  // Leaving saves nothing: the check-in comes back with the bell, and a running re-plan carries on.
  const closeRow = <CloseRow label="Close" onPress={() => router.back()} />;

  if (phase.name === 'loading' || phase.name === 'error') {
    return (
      <Screen>
        {closeRow}
        <ServerLoadState state={phase.name} onRetry={() => void load()} />
      </Screen>
    );
  }

  if (phase.name === 'refused' || isEmptyPhase(phase)) {
    const close = { label: 'OK', onPress: () => router.back() };
    const actions = {
      notDue: close,
      slow: close,
      failed: { label: 'Try again', onPress: () => void load() },
      updated: {
        label: 'See my updated week',
        onPress: () => router.replace('/(tabs)/plan'),
      },
    };
    const empty =
      phase.name === 'refused'
        ? { ...phase.refusal, action: close }
        : { ...EMPTY_STATES[phase.name], action: actions[phase.name] };
    return (
      <Screen>
        <ServerLoadState state="empty" empty={empty} />
      </Screen>
    );
  }

  if (phase.name === 'running') {
    return (
      <Screen>
        {closeRow}
        <View style={styles.reshaping}>
          <ActivityIndicator color={colors.accentCyan} />
          <Text variant="body" color="textSecondary" center>
            Reshaping your week…
          </Text>
        </View>
      </Screen>
    );
  }

  if (phase.name === 'done') {
    return (
      <Screen>
        <FooterScreen
          footer={
            <View style={styles.footer}>
              <Button label="See my updated week" onPress={() => router.replace('/(tabs)/plan')} />
            </View>
          }
        >
          <View style={styles.adjustedTop}>
            <View style={styles.successDisc}>
              <Check size={34} color={colors.accentGreen} strokeWidth={2.2} />
            </View>
            <Text variant="h1" center style={styles.h1}>
              Plan reshaped for you
            </Text>
            <Text variant="body" color="textSecondary" center style={styles.lead}>
              {phase.newTargetDate
                ? "I've eased this week back and added a gentle restart, so your goal moves a little later."
                : "I've eased this week back so you can restart gently. You're still on track."}
            </Text>
          </View>

          <View style={styles.beforeAfterCard}>
            <View style={styles.beforeRow}>
              <Text variant="meta" weight="500" color="textMuted" style={styles.strike}>
                Coming week · {weekRuns(phase.before)}
              </Text>
              <Text variant="meta" color="textMuted">
                before
              </Text>
            </View>
            <View style={styles.afterRow}>
              <View style={styles.afterLeft}>
                <View style={styles.afterTile}>
                  <Check size={18} color={colors.accentGreen} strokeWidth={2} />
                </View>
                <View>
                  <Text variant="cardTitle" weight="700" style={styles.afterTitle}>
                    Coming week · {weekRuns(phase.after)}
                  </Text>
                  <Text variant="meta" color="accentGreen">
                    lighter restart
                  </Text>
                </View>
              </View>
              <Text variant="meta" weight="600" color="accentGreen">
                now
              </Text>
            </View>
          </View>

          {phase.newTargetDate ? (
            <View style={styles.goalCard}>
              <Trophy size={20} color={colors.gold} strokeWidth={1.9} />
              <View>
                <Text variant="bodySmall" weight="600">
                  Goal → {dayMonth(phase.newTargetDate)}
                </Text>
                <Text variant="meta" color="textSecondary">
                  moved {phase.goalShiftDays / 7} week
                  {phase.goalShiftDays === 7 ? '' : 's'} later
                </Text>
              </View>
            </View>
          ) : null}
        </FooterScreen>
      </Screen>
    );
  }

  return (
    <Screen>
      <FooterScreen
        header={<CloseRow label="Dismiss" onPress={() => void dismiss()} disabled={starting || dismissing} />}
        footer={
          <View style={styles.footer}>
            <Button label="Adjust my plan" onPress={() => void adjust()} loading={starting} disabled={dismissing} />
            <Pressable style={styles.keep} onPress={() => void dismiss()} disabled={starting || dismissing} hitSlop={6}>
              <Text variant="body" weight="600" color="textSecondary">
                I'm fine — keep it as is
              </Text>
            </Pressable>
          </View>
        }
      >
        <View style={styles.promptTop}>
          <GradientTile size={72} radius={20} style={styles.avatar}>
            <MessageCircle size={38} color={colors.onAccent} strokeWidth={2} />
          </GradientTile>
          <Text variant="h1" center style={styles.h1}>
            Life happens — let's regroup
          </Text>
          <Text variant="body" color="textSecondary" center style={styles.lead}>
            You've missed the last {phase.missed} sessions. No guilt here — tell me what's going on and I'll reshape the
            week so it still fits.
          </Text>
        </View>

        <View style={styles.reasons}>
          {REASONS.map((r) => (
            <SelectRow key={r.value} label={r.label} selected={reason === r.value} onPress={() => setReason(r.value)} />
          ))}
          {dismissFailed ? (
            <ErrorBanner
              title="Couldn't save that"
              message="Your plan stays as it is, but I'll keep asking until this is saved. Check your connection and try again."
              retryLabel="Try again"
              onRetry={() => void dismiss()}
            />
          ) : null}
        </View>
      </FooterScreen>
    </Screen>
  );
}

const styles = StyleSheet.create({
  reshaping: {
    flex: 1,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 16,
    paddingBottom: 80,
  },
  closeRow: { paddingHorizontal: 24, paddingTop: 12, alignItems: 'flex-end' },
  promptTop: {
    paddingHorizontal: screenPadding.form,
    paddingTop: 20,
    alignItems: 'center',
  },
  avatar: { marginBottom: 22 },
  h1: { fontSize: 25, marginBottom: 12, lineHeight: 31 },
  lead: { lineHeight: 24 },
  reasons: { paddingHorizontal: screenPadding.form, paddingTop: 26, gap: 10 },
  // Below the scrolling body, so it never covers the last reason or card. Screen adds the home-bar inset.
  footer: { paddingHorizontal: screenPadding.form, paddingTop: 12, paddingBottom: 20 },
  keep: { alignItems: 'center', paddingTop: 12 },

  adjustedTop: {
    paddingHorizontal: screenPadding.form,
    paddingTop: 24,
    alignItems: 'center',
    paddingBottom: 4,
  },
  successDisc: {
    width: 64,
    height: 64,
    borderRadius: 32,
    backgroundColor: 'rgba(158,206,106,0.15)',
    alignItems: 'center',
    justifyContent: 'center',
    marginBottom: 20,
  },
  beforeAfterCard: {
    marginHorizontal: 22,
    marginTop: 26,
    backgroundColor: colors.card,
    borderRadius: 18,
    paddingVertical: 4,
    paddingHorizontal: 20,
  },
  beforeRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingVertical: 14,
    borderBottomWidth: 1,
    borderBottomColor: colors.stroke,
  },
  strike: { textDecorationLine: 'line-through' },
  afterRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    paddingVertical: 14,
  },
  afterLeft: { flexDirection: 'row', alignItems: 'center', gap: 11 },
  afterTile: {
    width: 34,
    height: 34,
    borderRadius: 9,
    backgroundColor: 'rgba(158,206,106,0.15)',
    alignItems: 'center',
    justifyContent: 'center',
  },
  afterTitle: { fontSize: 15 },
  goalCard: {
    marginHorizontal: 22,
    marginTop: 12,
    backgroundColor: colors.card,
    borderRadius: radii.card,
    paddingVertical: 16,
    paddingHorizontal: 18,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 13,
  },
});
