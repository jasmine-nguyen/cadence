import type { WorkoutStepBlock } from '@/api/server';

type Step = WorkoutStepBlock['steps'][number];
type Band = [number, number] | null;

/** A watch step as the server sends it; `band` null = her heart-rate values aren't saved. */
export function step(kind: Step['kind'], effort: string | null, durationS: number, band: Band): Step {
  return { kind, effort, durationS, hrLow: band ? band[0] : null, hrHigh: band ? band[1] : null };
}

export function stepBlock(header: WorkoutStepBlock['header'], steps: Step[], repeat = 1): WorkoutStepBlock {
  return { header, repeat, steps };
}

/** Warm-up walk, ×8 of run 1 min (122–137 bpm) + walk 2 min, cool-down walk; with or without bands. */
export function walkRunBlocks(bands = true): WorkoutStepBlock[] {
  const walk = (seconds: number) => step('walk', 'easy', seconds, bands ? [90, 120] : null);
  return [
    stepBlock('warmup', [walk(300)]),
    stepBlock('repeat', [step('run', 'easy', 60, bands ? [122, 137] : null), walk(120)], 8),
    stepBlock('cooldown', [walk(300)]),
  ];
}
