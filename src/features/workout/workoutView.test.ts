import type { WorkoutDetailReply } from '@/api/server';
import { workoutViewFromReply } from '@/features/workout/workoutView';

const walk = (durationS: number) => ({ kind: 'walk' as const, effort: 'easy', durationS, hrLow: 90, hrHigh: 120 });

// Wed 2 Dec 2026, week 3 of 8: a warm-up walk, repeat ×2 of run + walk, then a cool-down walk.
const reply: WorkoutDetailReply = {
  id: 'run-to-open',
  title: 'Easy run',
  date: '2026-12-02',
  sessionType: 'easy_run',
  status: 'planned',
  skipReason: null,
  minutes: 15,
  distanceKm: 2,
  week: { number: 3, total: 8 },
  canSkip: true,
  onWatchToday: false,
  blocks: [
    { header: 'warmup', repeat: 1, steps: [walk(300)] },
    {
      header: 'repeat',
      repeat: 2,
      steps: [{ kind: 'run', effort: 'easy', durationS: 150, hrLow: 100, hrHigh: 135 }, walk(60)],
    },
    { header: 'cooldown', repeat: 1, steps: [walk(30)] },
  ],
};

describe('workoutViewFromReply', () => {
  it('shows a planned run with its plan week, date, meta and numbered step blocks', () => {
    expect(workoutViewFromReply(reply, 'km')).toMatchObject({
      weekLabel: 'Week 3',
      dateLabel: '2 DEC 2026',
      weekdayLabel: 'WED',
      title: 'Easy run',
      meta: 'Easy run · 2.0 km · ~15 min',
      canSkip: true,
      statusNote: null,
      watchHint: true,
      skipWatchNote: null,
      blocks: [
        {
          index: 1,
          header: 'warmup',
          title: 'Warm-Up',
          steps: [{ label: '5 min', detail: 'easy · 90–120 bpm', kind: 'walk' }],
        },
        {
          index: 2,
          header: 'repeat',
          repeat: 2,
          steps: [
            { label: '2 min 30 s', detail: 'easy · 100–135 bpm', kind: 'run' },
            { label: '1 min', detail: 'easy · 90–120 bpm', kind: 'walk' },
          ],
        },
        {
          index: 3,
          header: 'plain',
          dimmed: true,
          steps: [{ label: '30 s', detail: 'easy · 90–120 bpm', kind: 'walk' }],
        },
      ],
    });
  });

  it('labels a run she added, which has no plan week', () => {
    expect(workoutViewFromReply({ ...reply, title: 'Added run', week: null }, 'km').weekLabel).toBe('Added run');
  });

  it.each([
    // [what changes, reply overrides, units, expected meta, expected status note, can skip, watch hint]
    ['units set to miles', {}, 'mi', 'Easy run · 1.2 mi · ~15 min', null, true, true],
    ['no distance', { distanceKm: null }, 'km', 'Easy run · ~15 min', null, true, true],
    ['no distance or minutes', { distanceKm: null, minutes: null }, 'km', 'Easy run', null, true, true],
    [
      'skipped because too busy',
      { status: 'skipped', skipReason: 'too-busy', canSkip: false },
      'km',
      'Easy run · 2.0 km · ~15 min',
      'Skipped · Too busy today',
      false,
      false,
    ],
    // The nightly check saved it missed: it's over, so no "Start this on your watch".
    ['missed', { status: 'missed', canSkip: false }, 'km', 'Easy run · 2.0 km · ~15 min', 'Missed', false, false],
  ] as const)(
    'with %s, the meta, status note and watch hint follow the reply',
    (_case, overrides, units, meta, statusNote, canSkip, watchHint) => {
      const view = workoutViewFromReply({ ...reply, ...overrides } as WorkoutDetailReply, units);
      expect({ meta: view.meta, statusNote: view.statusNote, canSkip: view.canSkip, watchHint: view.watchHint }).toEqual({
        meta,
        statusNote,
        canSkip,
        watchHint,
      });
    },
  );

  it.each([
    // [can skip, on the watch (today's run, or tomorrow's from 10pm), expected skip-sheet note]
    [true, true, 'This run stays on your watch. Just ignore it.'],
    [true, false, null],
    [false, true, null],
  ] as const)(
    'with canSkip %s and onWatchToday %s, the skip sheet note is %p',
    (canSkip, onWatchToday, skipWatchNote) => {
      expect(workoutViewFromReply({ ...reply, canSkip, onWatchToday }, 'km').skipWatchNote).toBe(skipWatchNote);
    },
  );
});

describe('workoutViewFromReply step rows', () => {
  // [A6] A step Cadence didn't name (no effort) or with no heart-rate band still reads cleanly, and so does a long one.
  it.each([
    [{ kind: 'run', effort: null, durationS: 90, hrLow: 140, hrHigh: 150 }, '1 min 30 s', '140–150 bpm'],
    [{ kind: 'run', effort: 'steady', durationS: 3600, hrLow: null, hrHigh: null }, '60 min', 'steady'],
    [{ kind: 'walk', effort: null, durationS: 45, hrLow: null, hrHigh: null }, '45 s', undefined],
  ] as const)('%o reads as %s · %s', (step, label, detail) => {
    const view = workoutViewFromReply({ ...reply, blocks: [{ header: 'plain', repeat: 1, steps: [step] }] }, 'km');
    expect(view.blocks).toEqual([{ index: 1, header: 'plain', steps: [{ label, detail, kind: step.kind }] }]);
  });

  // A run she added by distance: one easy step in metres, shown in her units.
  it.each([
    ['km', '5.0 km'],
    ['mi', '3.1 mi'],
  ] as const)('a distance step reads in %s as %s', (units, label) => {
    const step = { kind: 'run', effort: 'easy', durationS: null, distanceM: 5000, hrLow: 100, hrHigh: 135 } as const;
    const view = workoutViewFromReply({ ...reply, blocks: [{ header: 'plain', repeat: 1, steps: [step] }] }, units);
    expect(view.blocks[0].steps).toEqual([{ label, detail: 'easy · 100–135 bpm', kind: 'run' }]);
  });

  it.each([
    // [what changes, reply overrides, tips shown, no-heart-rate note shown]
    ['a planned easy run with bands', {}, 3, false],
    ['no heart-rate values saved', { blocks: [{ header: 'plain', repeat: 1, steps: [{ kind: 'run', effort: 'easy', durationS: 600, hrLow: null, hrHigh: null }] }] }, 2, true],
    ['a hard session', { sessionType: 'intervals' }, 0, false],
    // [A3] The note only goes with the tips: a hard session without bands gets neither.
    ['a hard session without heart-rate values', { sessionType: 'intervals', blocks: [{ header: 'plain', repeat: 1, steps: [{ kind: 'run', effort: 'hard', durationS: 60, hrLow: null, hrHigh: null }] }] }, 0, false],
    ['a done run', { status: 'done', canSkip: false }, 0, false],
    ['a skipped run', { status: 'skipped', skipReason: 'too-busy', canSkip: false }, 0, false],
  ] as const)('with %s, how it should feel shows %i tips', (_case, overrides, tips, note) => {
    const view = workoutViewFromReply({ ...reply, ...overrides } as WorkoutDetailReply, 'km');
    expect(view.guidance?.length ?? 0).toBe(tips);
    expect(view.noHeartRateNote != null).toBe(note);
  });

  it('a skip with no saved reason still says it was skipped', () => {
    expect(workoutViewFromReply({ ...reply, status: 'skipped', skipReason: null }, 'km').statusNote).toBe('Skipped');
  });
});
