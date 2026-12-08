import type { WorkoutStepBlock } from '@/api/server';
import { Units } from '@/state/types';
import { heartRateBand, Step, stepLength } from './stepFormat';

/** How an easy session should feel, for a beginner: Today's card and Workout Detail show these. */
const TALK_TEST_TIP = 'You can talk in full sentences while you run. That’s the talk test.';
export const TOO_HIGH_TIP = 'If your heart rate goes over the top of the range, slow down, even to a walk.';
const ENOUGH_TIP = 'Enough is finishing each run feeling you could do more. Speed doesn’t matter.';
export const RUN_FEEL_TIPS = [TALK_TEST_TIP, TOO_HIGH_TIP, ENOUGH_TIP];

/** Workout Detail's line when a session that gets the tips has no heart-rate targets (her values aren't saved). */
export const NO_HEART_RATE_NOTE = 'These steps have no heart-rate targets yet. Go by the talk test.';

function stepTarget(step: Step, units: Units): string {
  const length = stepLength(step, units);
  if (step.kind === 'walk') return `walk ${length}`;
  const band = heartRateBand(step);
  if (!band) return [`Run ${length}`, step.effort].filter(Boolean).join(' · ');
  const effort = step.effort && step.effort !== 'easy' ? ` ${step.effort}` : '';
  return `Run ${length}${effort} at ${band}`;
}

/** The session's target in one line from its main block (the first repeat, else the first block with a run: the
 * server's warm-up and cool-down are single walks), e.g. "Run 1 min at 122–137 bpm · walk 2 min"; without bands the
 * effort shows instead ("Run 1 min · easy · walk 2 min"). Null when no block has a run. */
export function runTargetLine(blocks: WorkoutStepBlock[], units: Units): string | null {
  const main =
    blocks.find((block) => block.header === 'repeat') ??
    blocks.find((block) => block.steps.some((step) => step.kind === 'run'));
  return main ? main.steps.map((step) => stepTarget(step, units)).join(' · ') : null;
}

export interface RunGuidance {
  tips: string[];
  /** NO_HEART_RATE_NOTE when no step has a heart-rate band, else null. */
  note: string | null;
}

/** How it should feel, for a planned session the server marks easy (`easySession`), else null. Without heart-rate
 * targets the "over the range" tip gives way to the no-heart-rate note. */
export function runGuidance(run: {
  status: string;
  easySession?: boolean;
  blocks?: WorkoutStepBlock[];
}): RunGuidance | null {
  if (run.status !== 'planned' || !run.easySession) return null;
  const hasBands = (run.blocks ?? []).some((block) => block.steps.some((s) => s.hrLow != null && s.hrHigh != null));
  return hasBands
    ? { tips: RUN_FEEL_TIPS, note: null }
    : { tips: RUN_FEEL_TIPS.filter((tip) => tip !== TOO_HIGH_TIP), note: NO_HEART_RATE_NOTE };
}
