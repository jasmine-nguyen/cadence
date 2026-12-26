import React, { createContext, useCallback, useContext, useMemo, useRef, useState } from 'react';
import { Alert } from 'react-native';
import {
  AuthState,
  Injury,
  OnboardingState,
  PlanState,
  TodayState,
  SettingsState,
  GoalType,
  JourneySummary,
  Sex,
} from './types';
import {
  seedPlan,
  seedSettings,
  seedFinishedWeeks,
  planGoalTitle,
} from './data';
import { buildJourneySummary } from './journey';
import { DEFAULT_STRENGTH_SESSION_MINUTES } from './weeklySplit';
import { DEFAULT_PROGRESSION } from './planProgression';
import { DEFAULT_STRENGTH_GOAL } from './strengthGoal';
import { isOffline, signIn } from '@/auth/cognito';
import { clearSession, saveSession } from '@/auth/session';
import { fetchMe, fetchToday, loginRefused, Me, TodayReply, updateMe } from '@/api/server';
import { forgetPushToken, registerQuietly } from '@/notifications/pushRegistration';
import { SAVED_SETTINGS, SavedSetting, settingsFromMe, settingsPatch } from './settings';

/** How long an account check made offline waits before trying `/me` again. */
const ACCOUNT_RETRY_MS = 5000;

// Blank profile and no goal date until she picks one in step 3; the background and goal keep the design's defaults.
const initialOnboarding: OnboardingState = {
  step: 1,
  profile: {},
  background: { ability: 'getting-back', frequency: 1, injuries: ['none'] },
  goal: {
    type: '5k',
    runDaysPerWeek: 4,
    strengthDaysPerWeek: 0,
    strengthSessionMinutes: DEFAULT_STRENGTH_SESSION_MINUTES,
    strengthGoal: DEFAULT_STRENGTH_GOAL,
    progression: DEFAULT_PROGRESSION,
    maxRunMin: null,
  },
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
      lthr: profile.lthr ?? me.lthrBpm ?? undefined,
      maxHr: profile.maxHr ?? me.maxHrBpm ?? undefined,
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
  /** Her /me has filled in `settings` (false until then and after sign out: they're still the defaults). */
  settingsLoaded: boolean;
  /** Summary of the finished plan (Plan · Finished), derived from the plan weeks. */
  journey: JourneySummary;
  /** Plan · Finished has been auto-presented once for this plan. */
  celebrationSeen: boolean;

  setOnboarding: React.Dispatch<React.SetStateAction<OnboardingState>>;
  toggleInjury: (injury: Injury) => void;

  setAuth: React.Dispatch<React.SetStateAction<AuthState>>;
  /** Forget the stored login on this phone. */
  signOut: () => Promise<void>;
  /**
   * Fetch `/me` to refresh the email; a refused account or login signs out. `untilOnline` tries again every
   * few seconds while offline, until it reaches the server or she signs out.
   */
  checkAccount: (options?: { untilOnline?: boolean }) => Promise<void>;
  /**
   * Log in, keep the login and check the account with `/me`. Throws the error to show; any `/me` failure but
   * offline signs out again. Offline clears the stored login too (nothing left behind Login for the next start),
   * unless `keepLoginOffline`: it's kept with auth still signed out, for the caller to decide (the sign-up's code
   * screen goes on signed in).
   */
  logIn: (email: string, password: string, options?: { keepLoginOffline?: boolean }) => Promise<void>;

  setTodayState: (s: TodayState) => void;
  markCelebrationSeen: () => void;
  /** Whether the next build replaces her current plan: true only from Plan's New plan, false from every other way in. */
  setReplacePlan: (replacePlan: boolean) => void;
  /** "What's next?" — pre-fill onboarding step 3 with the chosen goal. */
  beginNextPlan: (goal: GoalType) => void;
  /** A newly generated plan becomes the active one (seeded until CAD-48). */
  activateNewPlan: (goal: GoalType) => void;

  /**
   * Show the change straight away and save it to the server. A failed save puts the
   * old value back, says so and re-reads `/me` (it may have saved); a refused login signs out.
   */
  saveSettings: (change: Partial<SettingsState>) => Promise<void>;
  /** A failed save's `/me` re-read that hasn't worked yet: try it again (Settings coming into focus). */
  rereadSettingsIfOwed: () => void;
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
  // The settings as the server last replied (/me or a save), and per setting how many saves are still on their way.
  const serverSettings = useRef(seedSettings);
  const pendingSaves = useRef<Partial<Record<SavedSetting, number>>>({});
  // The server's settings on screen, except those a save still on its way will change (its value stays shown).
  const showServerSettings = useCallback(
    (s: SettingsState) => {
      const next = { ...s };
      for (const key of SAVED_SETTINGS) {
        if (!pendingSaves.current[key]) Object.assign(next, { [key]: serverSettings.current[key] });
      }
      return next;
    },
    [],
  );
  // Bumped by sign out, so a /me reply that arrives afterwards doesn't fill her settings back in.
  const signOuts = useRef(0);
  // Every sign-out still clearing a login: a log-in waits for them, so they can't clear or revoke the new one.
  const signingOut = useRef<Promise<unknown>>(Promise.resolve());
  // Her /me has filled in her settings: until then they're defaults, so a save could overwrite her saved ones.
  // The ref is for saveSettings' synchronous checks, `settingsLoaded` for screens: set both with `markSettingsLoaded`.
  const meApplied = useRef(false);
  const [settingsLoaded, setSettingsLoaded] = useState(false);
  const markSettingsLoaded = (loaded: boolean) => {
    meApplied.current = loaded;
    setSettingsLoaded(loaded);
  };
  // The last PATCH /me still on its way: the next save waits for it to settle, so the server applies them in order.
  const patchQueue = useRef<Promise<void> | null>(null);
  // A failed save's /me re-read hasn't reached the server yet: the next Today load or Settings focus tries again.
  const rereadOwed = useRef(false);
  // Number every /me request (reads and saves) and every /today read: only the newest read's reply is shown, so a
  // slow one started before a change or a save can't put the old values back.
  const latestMe = useRef(0);
  const latestToday = useRef(0);
  // Seeded until CAD-48 generates real plans.
  const [finishedWeeks] = useState(seedFinishedWeeks);
  const [celebrationSeen, setCelebrationSeen] = useState(false);

  // From the plan, not onboarding.goal: picking the next goal must not
  // rewrite the summary of the plan just finished.
  const journey = useMemo(
    () => buildJourneySummary(finishedWeeks, plan.goalType, planGoalTitle),
    [finishedWeeks, plan.goalType],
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
    markSettingsLoaded(false);
    rereadOwed.current = false;
    serverSettings.current = seedSettings;
    pendingSaves.current = {};
    putSettings(() => seedSettings);
    // The next login on this phone mustn't see her answers or her day.
    setOnboarding(initialOnboarding);
    setToday(null);
    setTodayLoadFailed(false);
    setTodayState('planned');
    setCelebrationSeen(false);
    // The keychain is emptied first; stopping reminders then runs as her login from memory (a failure mustn't stop it).
    const cleared = clearSession(forgetPushToken);
    signingOut.current = Promise.all([signingOut.current, cleared.catch(() => {})]);
    await cleared;
  }, [putSettings]);

  /** After a successful `/me`: her email, settings and saved answers, and this phone's push token on her account. */
  const applyMe = useCallback(
    (me: Me) => {
      setAuth((a) => (a.status === 'signedIn' ? { ...a, email: me.email } : a));
      serverSettings.current = settingsFromMe(me, serverSettings.current);
      putSettings((s) =>
        showServerSettings({ ...s, corosSyncedAt: me.corosSyncedAt, watchSyncPending: me.watchSyncPending }),
      );
      markSettingsLoaded(true);
      rereadOwed.current = false;
      setOnboarding((o) => onboardingFromMe(me, o));
      // Reminder on or off: the server then takes the token off whoever used this phone before (never prompts).
      void registerQuietly(false);
    },
    [putSettings, showServerSettings],
  );

  // Lives here, not in a screen, so it finishes after the start screen redirects away.
  const checkAccount = useCallback(
    async ({ untilOnline = false }: { untilOnline?: boolean } = {}) => {
      const started = signOuts.current;
      for (;;) {
        const n = ++latestMe.current;
        try {
          const me = await fetchMe();
          // Signed out while waiting: keep the email and settings cleared, even once someone else has logged in.
          // A newer /me request on its way (a read or a save) owns the outcome.
          if (signOuts.current === started && n === latestMe.current) applyMe(me);
          return;
        } catch (e) {
          // Offline or a server hiccup keeps her logged in.
          if (loginRefused(e)) await signOut();
          if (!untilOnline || !isOffline(e)) return;
        }
        await new Promise((resolve) => setTimeout(resolve, ACCOUNT_RETRY_MS));
        if (signOuts.current !== started) return;
      }
    },
    [signOut, applyMe],
  );

  /** Re-read /me, with later saves waiting for it (their replies are the newer). */
  const queueReread = useCallback(() => {
    rereadOwed.current = true;
    const reread = checkAccount().catch(() => {});
    patchQueue.current = reread;
    void reread.then(() => {
      if (patchQueue.current === reread) patchQueue.current = null;
    });
  }, [checkAccount]);

  // A save on its way settles it instead: its reply holds the whole profile, and its failure re-reads.
  const rereadSettingsIfOwed = useCallback(() => {
    if (rereadOwed.current && !patchQueue.current) queueReread();
  }, [queueReread]);

  const saveSettings = useCallback(
    async (change: Partial<SettingsState>) => {
      // Defaults on screen (e.g. reminder time) would overwrite her saved settings: fetch them first instead.
      if (!meApplied.current) {
        void checkAccount();
        Alert.alert("Couldn't save", 'Check your connection and try again.');
        return;
      }
      // A picked time also turns reminders on (the server's rule), so it's on its way for the switch too.
      const keys = SAVED_SETTINGS.filter(
        (key) => key in change || (key === 'dailyReminder' && 'reminderTime' in change),
      );
      for (const key of keys) pendingSaves.current[key] = (pendingSaves.current[key] ?? 0) + 1;

      const patch = settingsPatch(change, settingsNow.current.reminderTime);
      putSettings((s) => ({ ...s, ...change }));
      const started = signOuts.current;
      // Signed out while waiting its turn: send nothing, or it could land on the next person's account.
      const send = () => {
        if (signOuts.current !== started) return null;
        latestMe.current += 1; // a /me read started before this save mustn't show the values it replaces
        return updateMe(patch);
      };
      const sent = patchQueue.current ? patchQueue.current.then(send) : send();
      const settled = Promise.resolve(sent).then(() => {}, () => {});
      patchQueue.current = settled;
      void settled.then(() => {
        if (patchQueue.current === settled) patchQueue.current = null;
      });
      // Saves reach the server in order, so once this one settles every setting with no save still on its way
      // shows the server's value: from this reply, or put back after a failure. km→mi (A) failing while mi→km
      // (B) is on its way keeps km; a reminder turned on (A, failed) then a time picked (B, saved) ends on.
      const done = () => {
        for (const key of keys) pendingSaves.current[key] = (pendingSaves.current[key] ?? 1) - 1;
        putSettings(showServerSettings);
      };
      try {
        const reply = await sent;
        // Signed out meanwhile: her settings and the counts are already cleared.
        if (!reply || signOuts.current !== started) return;
        serverSettings.current = settingsFromMe(reply, serverSettings.current);
        rereadOwed.current = false;
        done();
        if (change.dailyReminder === true) await registerQuietly(true);
      } catch (e) {
        if (signOuts.current !== started) return;
        if (loginRefused(e)) {
          await signOut();
          return;
        }
        done();
        Alert.alert("Couldn't save", 'Check your connection and try again.');
        // The reply may be lost after the server saved it: show what it holds. A save made meanwhile goes after this
        // read (its reply is the newer); one already queued replies with the whole profile itself.
        if (!patchQueue.current || patchQueue.current === settled) queueReread();
        // It may have saved the reminder on: ask iOS now, or this phone is never registered (start-up never asks).
        if (change.dailyReminder === true) await registerQuietly(true);
      }
    },
    [putSettings, showServerSettings, signOut, checkAccount, queueReread],
  );

  const loadToday = useCallback(async () => {
    const n = ++latestToday.current;
    try {
      const started = signOuts.current;
      const reply = await fetchToday();
      // Signed out while waiting: keep Today cleared. A newer load on its way shows its own reply.
      if (signOuts.current !== started || n !== latestToday.current) return;
      setToday(reply);
      setTodayLoadFailed(false);
      setTodayState(reply.state);
      // Settings' COROS row follows the newest sync time (and pending sync), not the one /me had at app start.
      if (reply.state !== 'empty')
        putSettings((s) => ({
          ...s,
          corosSyncedAt: reply.corosSyncedAt ?? null,
          watchSyncPending: reply.watchSyncPending ?? false,
        }));
      // The server is back after a /me that failed (e.g. a 5xx at start, or a failed save's re-read): try it once more.
      if (!meApplied.current) void checkAccount();
      else rereadSettingsIfOwed();
    } catch (e) {
      if (loginRefused(e)) {
        await signOut();
        return;
      }
      if (n !== latestToday.current) return;
      // Keep the last reply: the error view still shows today's run from it.
      setTodayLoadFailed(true);
      setTodayState('error');
    }
  }, [signOut, putSettings, checkAccount, rereadSettingsIfOwed]);

  const logIn = useCallback(
    async (email: string, password: string, { keepLoginOffline = false }: { keepLoginOffline?: boolean } = {}) => {
      const tokens = await signIn(email, password);
      await signingOut.current;
      await saveSession(email, tokens);
      latestMe.current += 1; // an older account check's reply mustn't show over hers
      try {
        const me = await fetchMe();
        setAuth({ status: 'signedIn', email: me.email });
        applyMe(me);
      } catch (e) {
        // A refused account (not Jas's, or her email on another login) or a server error: don't keep the
        // login, or the next start would open her account on a phone showing Login. Offline keeps it only when
        // asked (verify.tsx's sign-up); clearSession, not signOut, so the code screen keeps her email for a retry.
        if (!isOffline(e)) await signOut();
        else if (!keepLoginOffline) await clearSession();
        throw e;
      }
    },
    [signOut, applyMe],
  );

  const markCelebrationSeen = useCallback(() => setCelebrationSeen(true), []);

  // Unchanged (the usual case for false) keeps the same state, so no store reader re-renders.
  const setReplacePlan = useCallback(
    (replacePlan: boolean) =>
      setOnboarding((o) => (Boolean(o.replacePlan) === replacePlan ? o : { ...o, replacePlan })),
    [],
  );

  const beginNextPlan = useCallback((goal: GoalType) => {
    setOnboarding((prev) => ({
      ...prev,
      replacePlan: false,
      step: 3,
      // Keep profile, background and run/strength days; the old target date has passed.
      goal: { ...prev.goal, type: goal, targetDate: undefined },
    }));
  }, []);

  const activateNewPlan = useCallback((goal: GoalType) => {
    setPlan({ ...seedPlan, goalType: goal });
    setTodayState('planned');
    setCelebrationSeen(false);
    setReplacePlan(false);
  }, [setReplacePlan]);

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
      settingsLoaded,
      journey,
      celebrationSeen,
      setOnboarding,
      toggleInjury,
      setAuth,
      signOut,
      checkAccount,
      logIn,
      setTodayState,
      markCelebrationSeen,
      setReplacePlan,
      beginNextPlan,
      activateNewPlan,
      saveSettings,
      rereadSettingsIfOwed,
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
      settingsLoaded,
      journey,
      celebrationSeen,
      toggleInjury,
      signOut,
      checkAccount,
      logIn,
      markCelebrationSeen,
      setReplacePlan,
      beginNextPlan,
      activateNewPlan,
      saveSettings,
      rereadSettingsIfOwed,
    ],
  );

  return <StoreContext.Provider value={value}>{children}</StoreContext.Provider>;
}

export function useStore(): Store {
  const ctx = useContext(StoreContext);
  if (!ctx) throw new Error('useStore must be used within a StoreProvider');
  return ctx;
}
