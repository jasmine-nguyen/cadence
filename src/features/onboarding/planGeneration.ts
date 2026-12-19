import { useCallback, useEffect, useRef, useState } from 'react';
import {
  fetchPlanGeneration,
  loginRefused,
  PlanGenerationReply,
  PlanGenerationStart,
  PlanGenerationStep,
  ServerError,
  startPlanGeneration,
} from '@/api/server';
import { estimateWithoutDate, goalDateInRange } from '@/features/onboarding/goalDate';
import { DEFAULT_PROGRESSION } from '@/state/planProgression';
import { useStore } from '@/state/store';
import type { OnboardingState } from '@/state/types';
import { DEFAULT_STRENGTH_SESSION_MINUTES } from '@/state/weeklySplit';
import { usePolling } from '@/features/usePolling';

const STEPS: PlanGenerationStep[] = ['analysing', 'paces', 'scheduling', 'syncing'];

/**
 * Her answers as `POST /plan/generate`'s body. Blank numbers stay undefined, so JSON leaves them out (heart rate:
 * both or neither);
 * "3+" is already 3. Her goal date (null: the goal's default length); the strength days she chose (0 if unset) and
 * their session length (30 min if unset); `runsOnly` (no Speediance login) sends 0 strength days but keeps her choice
 * in the store, so connecting Speediance later in onboarding brings it back. Also `POST /plan/estimate`'s body.
 */
export function planGenerationRequest(onboarding: OnboardingState, runsOnly = false): PlanGenerationStart {
  const { profile, background, goal } = onboarding;
  return {
    profile: {
      age: profile.age,
      weightKg: profile.weight,
      heightCm: profile.height,
      sex: profile.sex,
      // Only a whole pair: never null from onboarding, so a blank box can't clear saved values (Settings does that).
      ...(profile.lthr !== undefined && profile.maxHr !== undefined
        ? { lthrBpm: profile.lthr, maxHrBpm: profile.maxHr }
        : {}),
    },
    background: {
      ability: background.ability,
      runsPerWeekNow: background.frequency,
      injuries: background.injuries.filter((i) => i !== 'none'),
    },
    goal: {
      type: goal.type,
      runDays: goal.runDaysPerWeek,
      strengthDays: runsOnly ? 0 : goal.strengthDaysPerWeek ?? 0,
      strengthSessionMinutes: goal.strengthSessionMinutes ?? DEFAULT_STRENGTH_SESSION_MINUTES,
      progression: goal.progression ?? DEFAULT_PROGRESSION,
      maxRunMin: goal.maxRunMin ?? null,
      targetDate: goal.targetDate ?? null,
    },
  };
}

/** The ages the server takes (`backend/plan_generation.py`'s `goal_from_inputs`); change both together. */
export const AGE_RANGE = { min: 10, max: 100 };
/** The largest weight (kg) and height (cm) the server takes (`backend/app_api.py`'s `_valid_profile`); change both together. */
export const PROFILE_NUMBER_MAX = 1000;

/**
 * A step 1 box's text as the number to send, or undefined to leave it out: blank, unreadable, not positive,
 * a weight or height over PROFILE_NUMBER_MAX, or an age outside AGE_RANGE. Age is rounded to whole years.
 */
export function profileNumber(field: 'age' | 'weight' | 'height', text: string): number | undefined {
  const n = Number(text.trim().replace(',', '.'));
  if (!text.trim() || !Number.isFinite(n) || n <= 0) return undefined;
  if (field !== 'age') return n <= PROFILE_NUMBER_MAX ? n : undefined;
  const age = Math.round(n);
  return age >= AGE_RANGE.min && age <= AGE_RANGE.max ? age : undefined;
}

/** How many checklist steps are ticked: the ones before the server's current step, or all once done. */
export function checklistDone(step: PlanGenerationStep, status: PlanGenerationReply['status']): number {
  return status === 'done' ? STEPS.length : STEPS.indexOf(step);
}

export const WATCH_NOT_SYNCED_NOTE = 'Your runs reach your watch at the 10pm sync.';

/**
 * The Generating screen's checklist labels. Only an explicit `watchSynced === false` (the build finished
 * but COROS failed) swaps the last line for the 10pm note; undefined is a build still running or an older server.
 */
export function planChecklist(runDays: number, watchSynced: boolean | undefined): string[] {
  return [
    'Analysing your running background',
    // Not "heart-rate zones": without her heart-rate values the coach writes effort targets instead.
    'Setting your effort targets',
    `Scheduling around your ${runDays} days`,
    watchSynced === false ? WATCH_NOT_SYNCED_NOTE : 'Syncing to your COROS watch',
  ];
}

/**
 * Starts the build. Her goal date is checked in step 3, but the plan's start can move past it before the build
 * (picked on a Sunday evening, built after 21:00): the server then refuses the date (400), so when the estimate
 * confirms the date is now out of range, it's dropped (`dropDate`) and the build starts with the goal's default length.
 */
async function startWithoutStaleDate(body: PlanGenerationStart, dropDate: () => void): Promise<PlanGenerationReply> {
  const targetDate = body.goal.targetDate;
  try {
    return await startPlanGeneration(body);
  } catch (e) {
    if (!(e instanceof ServerError && e.status === 400) || !targetDate) throw e;
    if (goalDateInRange(targetDate, await estimateWithoutDate(body))) throw e;
    dropDate();
    return startPlanGeneration({ ...body, goal: { ...body.goal, targetDate: null } });
  }
}

export type PlanGenerationState =
  | 'starting'
  | 'running'
  | 'done'
  | 'failed'
  | 'planExists'
  | 'accountsMissing'
  | 'checkInRunning'
  | 'paceChangeRunning';

/**
 * Starts building her plan once, then follows the build every 2s until it's done or failed.
 * A build already running is just followed; `retry` starts again (or picks the running one back up).
 * `runsOnly`: she has no Speediance login, so the build asks for no strength days.
 */
export function usePlanGeneration(runsOnly = false) {
  const { onboarding, setOnboarding, signOut } = useStore();
  const [state, setState] = useState<PlanGenerationState>('starting');
  const [step, setStep] = useState<PlanGenerationStep>('analysing');
  // Failed because the server couldn't be reached (offline, a 5xx), not because the build failed.
  const [unreachable, setUnreachable] = useState(false);
  // The done reply's watchSynced: false when the plan saved but COROS failed.
  const [watchSynced, setWatchSynced] = useState<boolean | undefined>(undefined);
  const mounted = useRef(true);

  const refused = useCallback(
    async (e: unknown) => {
      if (loginRefused(e)) await signOut();
      else if (mounted.current) {
        // A refused request (4xx) is the build failing, not the connection.
        setUnreachable(!(e instanceof ServerError && e.status < 500));
        setState('failed');
      }
    },
    [signOut],
  );

  const start = useCallback(async () => {
    setState('starting');
    setUnreachable(false);
    setWatchSynced(undefined);
    try {
      const reply = await startWithoutStaleDate(planGenerationRequest(onboarding, runsOnly), () =>
        setOnboarding((prev) => ({ ...prev, goal: { ...prev.goal, targetDate: undefined } })),
      );
      if (!mounted.current) return;
      setStep(reply.step ?? 'analysing');
      setState('running');
    } catch (e) {
      if (!mounted.current) return;
      if (e instanceof ServerError && e.code === 'already building') setState('running');
      else if (e instanceof ServerError && e.code === 'plan exists') setState('planExists');
      else if (e instanceof ServerError && (e.code === 'accounts not connected' || e.code === 'gym not connected'))
        setState('accountsMissing');
      else if (e instanceof ServerError && e.code === 'check-in running') setState('checkInRunning');
      else if (e instanceof ServerError && e.code === 'pace change running') setState('paceChangeRunning');
      else await refused(e);
    }
  }, [onboarding, runsOnly, refused, setOnboarding]);

  useEffect(() => {
    mounted.current = true;
    start();
    return () => {
      mounted.current = false;
    };
    // Once on mount: a changed answer mustn't start a second (paid) build.
  }, []);

  usePolling(
    state === 'running',
    fetchPlanGeneration,
    (reply) => {
      if (reply.step) setStep(reply.step);
      if (reply.status === 'done') setWatchSynced(reply.watchSynced);
      // 'none' can't follow a started build; treat it like a failure so she can try again.
      if (reply.status !== 'running') setState(reply.status === 'done' ? 'done' : 'failed');
    },
    refused,
  );

  return { state, step, unreachable, watchSynced, retry: start };
}
