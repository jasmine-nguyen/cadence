import type { WorkoutStepBlock } from '@/api/server';
import { Units } from '@/state/types';
import { formatDistance } from '@/state/units';

type Step = WorkoutStepBlock['steps'][number];

/** How an easy session should feel, for a beginner: Today's card and Workout Detail show these. */
const TALK_TEST_TIP = 'You can talk in full sentences while you run. That’s the talk test.';
const TOO_HIGH_TIP = 'If your heart rate goes over the top of the range, slow down, even to a walk.';
const ENOUGH_TIP = 'Enough is finishing each run feeling you could do more. Speed doesn’t matter.';
export const RUN_FEEL_TIPS = [TALK_TEST_TIP, TOO_HIGH_TIP, ENOUGH_TIP];

/** Workout Detail's line when a session that gets the tips has no heart-rate targets (her values aren't saved). */
export const NO_HEART_RATE_NOTE = 'These steps have no heart-rate targets yet. Go by the talk test.';

/** Sessions run easy all through (an added run is `easy_run`); hard ones and strides get no easy-run tips. */
const EASY_GUIDANCE_SESSION_TYPES = ['walk_run', 'easy_run', 'long_easy_run'];

/** Seconds as "5 min", "30 s" or "2 min 30 s". */
function durationLabel(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  const rest = seconds % 60;
  if (!minutes) return `${rest} s`;
  return rest ? `${minutes} min ${rest} s` : `${minutes} min`;
}

/** "1 min", or a distance step's length in her units (a run she added by distance has metres and no time). */
export function stepLength(step: Step, units: Units): string {
  return step.durationS != null ? durationLabel(step.durationS) : formatDistance((step.distanceM ?? 0) / 1000, units);
}

/** "122–137 bpm"; null without both ends (her heart-rate values aren't saved). */
export function heartRateBand(step: Step): string | null {
  return step.hrLow != null && step.hrHigh != null ? `${step.hrLow}–${step.hrHigh} bpm` : null;
}

export function hasHeartRateTargets(blocks: WorkoutStepBlock[]): boolean {
  return blocks.some((block) => block.steps.some((step) => heartRateBand(step) != null));
}

function stepTarget(step: Step, units: Units): string {
  const length = stepLength(step, units);
  if (step.kind === 'walk') return `walk ${length}`;
  const band = heartRateBand(step);
  if (!band) return [`Run ${length}`, step.effort].filter(Boolean).join(' · ');
  const effort = step.effort && step.effort !== 'easy' ? ` ${step.effort}` : '';
  return `Run ${length}${effort} at ${band}`;
}

/** The session's target in one line from its main block (the first repeat, else the first non-warm-up/cool-down
 * block with a run), e.g. "Run 1 min at 122–137 bpm · walk 2 min"; without bands the effort shows instead
 * ("Run 1 min · easy · walk 2 min"). Null when no block has a run. */
export function runTargetLine(blocks: WorkoutStepBlock[], units: Units): string | null {
  const main =
    blocks.find((block) => block.header === 'repeat') ??
    blocks.find(
      (block) => block.header !== 'warmup' && block.header !== 'cooldown' && block.steps.some((s) => s.kind === 'run'),
    );
  return main ? main.steps.map((step) => stepTarget(step, units)).join(' · ') : null;
}

/** The how-it-should-feel tips for an easy or walk/run session, else null. Without heart-rate targets the "over the
 * range" tip is left out. */
export function runGuidance(sessionType: string | null, hasBands: boolean): string[] | null {
  if (!sessionType || !EASY_GUIDANCE_SESSION_TYPES.includes(sessionType)) return null;
  return hasBands ? RUN_FEEL_TIPS : [TALK_TEST_TIP, ENOUGH_TIP];
}
