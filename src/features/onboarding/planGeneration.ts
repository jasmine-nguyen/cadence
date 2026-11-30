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
import { useStore } from '@/state/store';
import type { OnboardingState } from '@/state/types';

const POLL_MS = 2000;
const STEPS: PlanGenerationStep[] = ['analysing', 'paces', 'scheduling', 'syncing'];

/**
 * Her answers as `POST /plan/generate`'s body. Blank numbers stay undefined, so JSON leaves them out;
 * "3+" is already 3. No target date (no picker yet) and 0 strength days (ADR-007).
 */
export function planGenerationRequest(onboarding: OnboardingState): PlanGenerationStart {
  const { profile, background, goal } = onboarding;
  return {
    profile: { age: profile.age, weightKg: profile.weight, heightCm: profile.height, sex: profile.sex },
    background: {
      ability: background.ability,
      runsPerWeekNow: background.frequency,
      injuries: background.injuries.filter((i) => i !== 'none'),
    },
    goal: { type: goal.type, runDays: goal.runDaysPerWeek, strengthDays: 0 },
  };
}

/** How many checklist steps are ticked: the ones before the server's current step, or all once done. */
export function checklistDone(step: PlanGenerationStep, status: PlanGenerationReply['status']): number {
  return status === 'done' ? STEPS.length : STEPS.indexOf(step);
}

export type PlanGenerationState = 'starting' | 'running' | 'done' | 'failed' | 'planExists';

/**
 * Starts building her plan once, then follows the build every 2s until it's done or failed.
 * A build already running is just followed; `retry` starts again (or picks the running one back up).
 */
export function usePlanGeneration() {
  const { onboarding, signOut } = useStore();
  const [state, setState] = useState<PlanGenerationState>('starting');
  const [step, setStep] = useState<PlanGenerationStep>('analysing');
  // Failed because the server couldn't be reached (offline, a 5xx), not because the build failed.
  const [unreachable, setUnreachable] = useState(false);
  const mounted = useRef(true);

  const refused = useCallback(
    async (e: unknown) => {
      if (loginRefused(e)) await signOut();
      else if (mounted.current) {
        setUnreachable(true);
        setState('failed');
      }
    },
    [signOut],
  );

  const start = useCallback(async () => {
    setState('starting');
    setUnreachable(false);
    try {
      const reply = await startPlanGeneration(planGenerationRequest(onboarding));
      if (!mounted.current) return;
      setStep(reply.step ?? 'analysing');
      setState('running');
    } catch (e) {
      if (!mounted.current) return;
      if (e instanceof ServerError && e.code === 'already building') setState('running');
      else if (e instanceof ServerError && e.code === 'plan exists') setState('planExists');
      else await refused(e);
    }
  }, [onboarding, refused]);

  useEffect(() => {
    mounted.current = true;
    start();
    return () => {
      mounted.current = false;
    };
    // Once on mount: a changed answer mustn't start a second (paid) build.
  }, []);

  useEffect(() => {
    if (state !== 'running') return;
    let stopped = false;
    const timer = setInterval(async () => {
      try {
        const reply = await fetchPlanGeneration();
        if (stopped) return;
        if (reply.step) setStep(reply.step);
        // 'none' can't follow a started build; treat it like a failure so she can try again.
        if (reply.status !== 'running') setState(reply.status === 'done' ? 'done' : 'failed');
      } catch (e) {
        if (!stopped) await refused(e);
      }
    }, POLL_MS);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [state, refused]);

  return { state, step, unreachable, retry: start };
}
