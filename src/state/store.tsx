import React, { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react';
import { Alert } from 'react-native';
import {
  AuthState,
  Injury,
  OnboardingState,
  PlanState,
  TodayState,
  SettingsState,
  InsightsData,
  GoalType,
  JourneySummary,
  Sex,
} from './types';
import {
  seedPlan,
  seedSettings,
  seedInsights,
  seedFinishedWeeks,
  seedFinalWeek,
  planGoalTitle,
} from './data';
import { buildJourneySummary } from './journey';
import { signIn } from '@/auth/cognito';
import { clearSession, saveSession } from '@/auth/session';
import { fetchMe, fetchToday, loginRefused, Me, ServerError, TodayReply, updateMe } from '@/api/server';
import { forgetPushToken, registerForReminders } from '@/notifications/pushRegistration';
import { settingsFromMe, settingsPatch } from './settings';

/**
 * Register this phone for the daily reminder. `ask` (turning the switch on) may show iOS's prompt, and says so
 * when notifications are off; on load it only refreshes an allowed phone's token. Failures never block anything.
 */
async function registerQuietly(ask: boolean): Promise<void> {
  try {
    const result = await registerForReminders({ ask });
    if (result === 'denied' && ask) {
      Alert.alert('Notifications are off', 'Turn on notifications for Cadence in iPhone Settings.');
    }
  } catch {
    // No push token (e.g. a simulator) or offline: the reminder stays saved; the next load tries again.
  }
}

// Blank profile and no target date (no picker yet); the background and goal keep the design's defaults.
const initialOnboarding: OnboardingState = {
  step: 1,
  profile: {},
  background: { ability: 'getting-back', frequency: 1, injuries: ['none'] },
  goal: { type: '5k', runDaysPerWeek: 4, strengthDaysPerWeek: 0 },
};

/** Onboarding pre-filled from her saved profile: saved answers fill what she hasn't typed. */
function onboardingFromMe(me: Me, prev: OnboardingState): OnboardingState {
  const { profile, background } = prev;
  return {
    ...prev,
    profile: {
      age: profile.age ?? me.age ?? undefined,
      weight: profile.weight ?? me.weightKg ?? undefined,
      height: profile.height ?? me.heightCm ?? undefined,
      sex: profile.sex ?? (me.sex as Sex | null) ?? undefined,
    },
    background: {
      ability: me.runningBackground ?? background.ability,
      frequency:
        me.runsPerWeekNow === null ? background.frequency : (Math.min(me.runsPerWeekNow, 3) as 0 | 1 | 2 | 3),
      injuries: me.injuries === null ? background.injuries : me.injuries.length ? me.injuries : ['none'],
    },
  };
}

const initialAuth: AuthState = { status: 'checking', email: '' };

interface Store {
  onboarding: OnboardingState;
  auth: AuthState;
  plan: PlanState;
  /** Which of the designed Today variants to render. */
  todayState: TodayState;
  /** The last `GET /today` reply; null until the first one arrives. */
  today: TodayReply | null;
  /** The last `GET /today` failed (not a refused login): the error view is real, not a preview. */
  todayLoadFailed: boolean;
  /** Fetch `/today` and show its state; a failure shows the error view, a refused login signs out. */
  loadToday: () => Promise<void>;
  settings: SettingsState;
  insights: InsightsData;
  /** Summary of the finished plan (Plan · Finished), derived from the plan weeks. */
  journey: JourneySummary;
  /** Plan · Finished has been auto-presented once for this plan. */
  celebrationSeen: boolean;

  setOnboarding: React.Dispatch<React.SetStateAction<OnboardingState>>;
  toggleInjury: (injury: Injury) => void;

  setAuth: React.Dispatch<React.SetStateAction<AuthState>>;
  /** Forget the stored login on this phone. */
  signOut: () => Promise<void>;
  /** Fetch `/me` to refresh the email; a refused account or login signs out. */
  checkAccount: () => Promise<void>;
  /**
   * Log in, keep the login and check the account with `/me`. Throws the error
   * to show; a refused account (`notAllowed`) is signed out again first.
   */
  logIn: (email: string, password: string) => Promise<void>;

  setTodayState: (s: TodayState) => void;
  /** The plan's final session is done → Today · Finished. */
  finishPlan: () => void;
  markCelebrationSeen: () => void;
  /** "What's next?" — pre-fill onboarding step 3 with the chosen goal. */
  beginNextPlan: (goal: GoalType) => void;
  /** A newly generated plan becomes the active one (seeded until CAD-48). */
  activateNewPlan: (goal: GoalType, runDaysPerWeek: number, strengthDaysPerWeek: number) => void;

  /**
   * Show the change straight away and save it to the server. A failed save puts the
   * old value back and says so; a refused login signs out.
   */
  saveSettings: (change: Partial<SettingsState>) => Promise<void>;
  setInsightsReady: (ready: boolean) => void;
}

const StoreContext = createContext<Store | null>(null);

export function StoreProvider({ children }: { children: React.ReactNode }) {
  const [onboarding, setOnboarding] = useState(initialOnboarding);
  const [auth, setAuth] = useState(initialAuth);
  const [plan, setPlan] = useState(seedPlan);
  const [todayState, setTodayState] = useState<TodayState>('planned');
  const [today, setToday] = useState<TodayReply | null>(null);
  const [todayLoadFailed, setTodayLoadFailed] = useState(false);
  const [settings, setSettings] = useState(seedSettings);
  // What's on screen right now, kept in step with `settings` so a save knows the value it replaces.
  const settingsNow = useRef(seedSettings);
  const putSettings = useCallback((update: (s: SettingsState) => SettingsState) => {
    settingsNow.current = update(settingsNow.current);
    setSettings(settingsNow.current);
  }, []);
  // Per setting, the newest save's number: only that save may change it when its reply comes back.
  const saveSeq = useRef(0);
  const latestSave = useRef<Partial<Record<keyof SettingsState, number>>>({});
  // Bumped by sign out, so a /me reply that arrives afterwards doesn't fill her settings back in.
  const signOuts = useRef(0);
  const [insights, setInsights] = useState(seedInsights);
  // Seeded until CAD-48 generates real plans.
  const [finishedWeeks] = useState(seedFinishedWeeks);
  const [celebrationSeen, setCelebrationSeen] = useState(false);

  // From the plan, not onboarding.goal: picking the next goal must not
  // rewrite the summary of the plan just finished.
  const journey = useMemo(
    () => buildJourneySummary(finishedWeeks, plan.goalType, planGoalTitle),
    [finishedWeeks, plan.goalType],
  );

  const setInsightsReady = useCallback(
    (ready: boolean) => setInsights((i) => ({ ...i, ready })),
    [],
  );

  const toggleInjury = useCallback((injury: Injury) => {
    setOnboarding((prev) => {
      const has = prev.background.injuries.includes(injury);
      // "none" is exclusive with the specific injuries.
      let next: Injury[];
      if (injury === 'none') {
        next = has ? [] : ['none'];
      } else {
        const without = prev.background.injuries.filter((i) => i !== 'none');
        next = has ? without.filter((i) => i !== injury) : [...without, injury];
      }
      return { ...prev, background: { ...prev.background, injuries: next } };
    });
  }, []);

  const signOut = useCallback(async () => {
    setAuth({ status: 'signedOut', email: '' });
    signOuts.current += 1;
    latestSave.current = {};
    putSettings(() => seedSettings);
    // Before the login is cleared, while the call can still be made; a failure mustn't stop the sign out.
    await forgetPushToken().catch(() => {});
    await clearSession();
  }, [putSettings]);

  // Lives here, not in a screen, so it finishes after the start screen redirects away.
  const checkAccount = useCallback(async () => {
    try {
      const started = signOuts.current;
      const me = await fetchMe();
      // Signed out while waiting: keep the email and settings cleared.
      setAuth((a) => (a.status === 'signedIn' ? { ...a, email: me.email } : a));
      if (signOuts.current === started) {
        putSettings((s) => settingsFromMe(me, s));
        setOnboarding((o) => onboardingFromMe(me, o));
        if (me.reminderTime !== null) void registerQuietly(false);
      }
    } catch (e) {
      // Offline or a server hiccup keeps her logged in.
      if (loginRefused(e)) await signOut();
    }
  }, [signOut, putSettings]);

  const saveSettings = useCallback(
    async (change: Partial<SettingsState>) => {
      const keys = Object.keys(change) as (keyof SettingsState)[];
      const previous = settingsNow.current;
      const mine: Partial<Record<keyof SettingsState, number>> = {};
      for (const key of keys) {
        saveSeq.current += 1;
        mine[key] = saveSeq.current;
        latestSave.current[key] = saveSeq.current;
      }
      // Copy `from`'s value only for the keys this save is still the newest for, so a
      // slow old reply can't undo a newer change: km→mi (save A) then mi→km (save B),
      // with A's reply arriving after B's, still ends on km.
      const ifStillLatest = (from: SettingsState) => (s: SettingsState) => {
        const next = { ...s };
        for (const key of keys) {
          if (latestSave.current[key] === mine[key]) Object.assign(next, { [key]: from[key] });
        }
        return next;
      };

      putSettings((s) => ({ ...s, ...change }));
      try {
        const reply = await updateMe(settingsPatch(change, previous.reminderTime));
        putSettings((s) => ifStillLatest(settingsFromMe(reply, s))(s));
        if (change.dailyReminder === true) await registerQuietly(true);
      } catch (e) {
        if (loginRefused(e)) {
          await signOut();
          return;
        }
        putSettings(ifStillLatest(previous));
        Alert.alert("Couldn't save", 'Check your connection and try again.');
      }
    },
    [putSettings, signOut],
  );

  const loadToday = useCallback(async () => {
    try {
      const reply = await fetchToday();
      setToday(reply);
      setTodayLoadFailed(false);
      setTodayState(reply.state);
      // Settings' COROS row follows the newest sync time, not the one /me had at app start.
      if (reply.state !== 'empty') putSettings((s) => ({ ...s, corosSyncedAt: reply.corosSyncedAt ?? null }));
    } catch (e) {
      if (loginRefused(e)) {
        await signOut();
        return;
      }
      // Keep the last reply: the error view still shows today's run from it.
      setTodayLoadFailed(true);
      setTodayState('error');
    }
  }, [signOut, putSettings]);

  const logIn = useCallback(
    async (email: string, password: string) => {
      await saveSession(email, await signIn(email, password));
      try {
        const me = await fetchMe();
        setAuth({ status: 'signedIn', email: me.email });
        putSettings((s) => settingsFromMe(me, s));
        setOnboarding((o) => onboardingFromMe(me, o));
        if (me.reminderTime !== null) void registerQuietly(false);
      } catch (e) {
        // Only Jas's account is let in: don't keep anyone else's login.
        if (e instanceof ServerError && e.kind === 'notAllowed') await signOut();
        throw e;
      }
    },
    [signOut, putSettings],
  );

  const finishPlan = useCallback(() => {
    setPlan((p) => ({
      ...p,
      status: 'finished',
      currentWeek: p.totalWeeks,
      week: seedFinalWeek,
    }));
    setTodayState('finished');
  }, []);

  const markCelebrationSeen = useCallback(() => setCelebrationSeen(true), []);

  const beginNextPlan = useCallback((goal: GoalType) => {
    setOnboarding((prev) => ({
      ...prev,
      step: 3,
      // Keep profile, background and run/strength days; the old target date has passed.
      goal: { ...prev.goal, type: goal, targetDate: undefined },
    }));
  }, []);

  const activateNewPlan = useCallback(
    (goal: GoalType, runDaysPerWeek: number, strengthDaysPerWeek: number) => {
      setPlan({ ...seedPlan, goalType: goal, runDaysPerWeek, strengthDaysPerWeek });
      setTodayState('planned');
      setCelebrationSeen(false);
    },
    [],
  );

  const value = useMemo<Store>(
    () => ({
      onboarding,
      auth,
      plan,
      todayState,
      today,
      todayLoadFailed,
      loadToday,
      settings,
      insights,
      journey,
      celebrationSeen,
      setOnboarding,
      toggleInjury,
      setAuth,
      signOut,
      checkAccount,
      logIn,
      setTodayState,
      finishPlan,
      markCelebrationSeen,
      beginNextPlan,
      activateNewPlan,
      saveSettings,
      setInsightsReady,
    }),
    [
      onboarding,
      auth,
      plan,
      todayState,
      today,
      todayLoadFailed,
      loadToday,
      settings,
      insights,
      journey,
      celebrationSeen,
      toggleInjury,
      signOut,
      checkAccount,
      logIn,
      finishPlan,
      markCelebrationSeen,
      beginNextPlan,
      activateNewPlan,
      saveSettings,
      setInsightsReady,
    ],
  );

  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>;
}

export function useStore(): Store {
  const ctx = useContext(StoreContext);
  if (!ctx) throw new Error('useStore must be used within a StoreProvider');
  return ctx;
}
