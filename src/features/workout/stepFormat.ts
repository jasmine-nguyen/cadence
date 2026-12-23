import type { WorkoutStepBlock } from '@/api/server';
import { Units } from '@/state/types';
import { formatDistance } from '@/state/units';

export type Step = WorkoutStepBlock['steps'][number];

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

/** "Easy walk", or just "Run" for a step with no effort: the step's name on the run page, like a watch's step card. */
export function stepName(step: Step): string {
  const name = step.effort ? `${step.effort} ${step.kind}` : step.kind;
  return name.charAt(0).toUpperCase() + name.slice(1);
}
