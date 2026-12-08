import { NO_HEART_RATE_NOTE, RUN_FEEL_TIPS, runGuidance, runTargetLine, TOO_HIGH_TIP } from '@/features/workout/runTarget';
import { step, stepBlock, walkRunBlocks } from '@/test-support/workoutSteps';

const warmup = stepBlock('warmup', [step('walk', 'easy', 300, [90, 120])]);
const cooldown = stepBlock('cooldown', [step('walk', 'easy', 300, [90, 120])]);

describe('runTargetLine', () => {
  it.each([
    ['a walk/run: the repeat block', walkRunBlocks(), 'km', 'Run 1 min at 122–137 bpm · walk 2 min'],
    ['a walk/run without heart-rate values', walkRunBlocks(false), 'km', 'Run 1 min · easy · walk 2 min'],
    [
      'a single easy run between warm-up and cool-down walks',
      [warmup, stepBlock('plain', [step('run', 'easy', 1200, [100, 135])]), cooldown],
      'km',
      'Run 20 min at 100–135 bpm',
    ],
    [
      'a run she added by distance, in miles',
      [stepBlock('plain', [{ kind: 'run', effort: 'easy', durationS: null, distanceM: 3219, hrLow: 100, hrHigh: 135 }])],
      'mi',
      'Run 2.0 mi at 100–135 bpm',
    ],
    ['a hard run names its effort', [stepBlock('repeat', [step('run', 'hard', 60, [148, 162])], 6)], 'km',
      'Run 1 min hard at 148–162 bpm'],
    ['a hard run without heart-rate values', [stepBlock('plain', [step('run', 'hard', 90, null)])], 'km',
      'Run 1 min 30 s · hard'],
    ['a run step Cadence did not name', [stepBlock('plain', [step('run', null, 600, null)])], 'km', 'Run 10 min'],
    ['only walks', [warmup, cooldown], 'km', null],
  ] as const)('%s', (_case, blocks, units, expected) => {
    expect(runTargetLine([...blocks], units)).toBe(expected);
  });
});

describe('runGuidance', () => {
  const planned = { status: 'planned', easySession: true, blocks: walkRunBlocks() };

  it('gives a planned easy session all the tips when its steps have heart-rate bands', () => {
    expect(runGuidance(planned)).toEqual({ tips: RUN_FEEL_TIPS, note: null });
  });

  // [A2] Without bands the "over the range" tip gives way to the no-heart-rate note.
  it('drops the over-the-range tip and adds the note without heart-rate bands', () => {
    const guidance = runGuidance({ ...planned, blocks: walkRunBlocks(false) })!;
    expect(guidance.tips).not.toContain(TOO_HIGH_TIP);
    expect(guidance.tips).toHaveLength(RUN_FEEL_TIPS.length - 1);
    expect(guidance.note).toBe(NO_HEART_RATE_NOTE);
  });

  it.each([
    ['a hard session', { easySession: false }],
    ['an older server that sends no easy flag', { easySession: undefined }],
    ['a done run', { status: 'done' }],
    ['a missed run', { status: 'missed' }],
  ])('gives none for %s', (_case, overrides) => {
    expect(runGuidance({ ...planned, ...overrides })).toBeNull();
  });
});
