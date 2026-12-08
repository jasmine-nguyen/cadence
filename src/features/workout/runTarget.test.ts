import type { WorkoutStepBlock } from '@/api/server';
import { runGuidance, runTargetLine } from '@/features/workout/runTarget';

type Step = WorkoutStepBlock['steps'][number];
const walk: Step = {
  kind: 'walk',
  effort: 'easy',
  durationS: 300,
  hrLow: 90,
  hrHigh: 120,
};
const block = (header: WorkoutStepBlock['header'], ...steps: Step[]): WorkoutStepBlock => ({
  header,
  repeat: 1,
  steps,
});

describe('runTargetLine', () => {
  it.each([
    [
      'a single easy run between warm-up and cool-down walks',
      [
        block('warmup', walk),
        block('plain', {
          kind: 'run',
          effort: 'easy',
          durationS: 1200,
          hrLow: 100,
          hrHigh: 135,
        }),
        block('cooldown', walk),
      ],
      'km',
      'Run 20 min at 100–135 bpm',
    ],
    [
      'a run she added by distance, in miles',
      [
        block('plain', {
          kind: 'run',
          effort: 'easy',
          durationS: null,
          distanceM: 3219,
          hrLow: 100,
          hrHigh: 135,
        }),
      ],
      'mi',
      'Run 2.0 mi at 100–135 bpm',
    ],
    [
      'a hard run without heart-rate values',
      [
        block('plain', {
          kind: 'run',
          effort: 'hard',
          durationS: 90,
          hrLow: null,
          hrHigh: null,
        }),
      ],
      'km',
      'Run 1 min 30 s · hard',
    ],
    [
      'a run step Cadence did not name, without heart-rate values',
      [
        block('plain', {
          kind: 'run',
          effort: null,
          durationS: 600,
          hrLow: null,
          hrHigh: null,
        }),
      ],
      'km',
      'Run 10 min',
    ],
    ['only walks', [block('warmup', walk), block('cooldown', walk)], 'km', null],
  ] as const)('%s', (_case, blocks, units, expected) => {
    expect(runTargetLine([...blocks], units)).toBe(expected);
  });
});

describe('runGuidance', () => {
  it.each([['strides'], ['tempo'], ['benchmark'], [null]])('gives no easy-run tips for %s', (sessionType) => {
    expect(runGuidance(sessionType, true)).toBeNull();
  });

  // [A2] Every easy session type gets the tips; without bands the "over the range" tip is dropped.
  it.each([
    ['walk_run', true, 3],
    ['easy_run', false, 2],
    ['long_easy_run', true, 3],
    ['long_easy_run', false, 2],
  ] as const)('gives %s (bands %s) %i tips', (sessionType, hasBands, count) => {
    const tips = runGuidance(sessionType, hasBands)!;
    expect(tips).toHaveLength(count);
    expect(tips.some((tip) => tip.includes('top of the range'))).toBe(hasBands);
  });
});
