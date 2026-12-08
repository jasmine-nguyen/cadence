import type { CheckInState, TodayReply, TodayResult, TodayWorkout, WorkoutStepBlock } from '@/api/server';
import { todayViewFromReply, todayViewFromSeed } from '@/features/today/todayView';

describe('todayViewFromReply', () => {
  // [A3] Today's run card carries the run's id, so tapping it opens that run in Workout Detail.
  it("gives today's run card the run's id", () => {
    const reply: TodayReply = {
      state: 'planned',
      week: { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 1, minutesDone: 0, minutesPlanned: 30 },
      strip: [{ date: '2026-11-25', isToday: true, dot: 'today' }],
      workout: {
        id: 'run-42',
        title: 'Easy run',
        sessionType: 'easy_run',
        date: '2026-11-25',
        minutes: 30,
        distanceKm: null,
        why: null,
        status: 'planned',
      },
      checkIn: null,
      targetDate: null,
    };
    expect(todayViewFromReply(reply, 'km').workout).toMatchObject({ id: 'run-42', title: 'Easy run' });

    // From 22:00 the nightly check may have saved it missed: it reads missed, as on Plan, not as a run to start.
    const missed = { ...reply, workout: { ...reply.workout!, status: 'missed' as const } };
    expect(todayViewFromReply(reply, 'km').workout).toMatchObject({ metaLabel: '~30 min', missed: false });
    expect(todayViewFromReply(missed, 'km').workout).toMatchObject({ metaLabel: 'missed', missed: true });
  });

  it('badges the bell only while the missed-runs check-in is due', () => {
    const planned = (checkIn: CheckInState): Extract<TodayReply, { state: 'planned' }> => ({
      state: 'planned',
      week: { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 2, minutesDone: 0, minutesPlanned: 60 },
      strip: [{ date: '2026-11-25', isToday: true, dot: null }],
      workout: null,
      checkIn,
      targetDate: null,
    });

    expect(todayViewFromReply(planned({ due: true, missedInARow: 2 }), 'km').checkInDue).toBe(true);
    expect(todayViewFromReply(planned({ due: false, missedInARow: 1 }), 'km').checkInDue).toBe(false);
    expect(todayViewFromReply(planned(null), 'km').checkInDue).toBe(false);
  });

  // A week with no runs planned leaves the ring empty, never NaN.
  it('leaves the week ring empty when no runs are planned this week', () => {
    const reply: TodayReply = {
      state: 'planned',
      week: { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 0, minutesDone: 0, minutesPlanned: 0 },
      strip: [{ date: '2026-11-25', isToday: true, dot: null }],
      workout: null,
      checkIn: null,
      targetDate: null,
    };
    expect(todayViewFromReply(reply, 'km').progress).toBe(0);
  });

  it("shows today's strength day with each exercise's sets, grouping equal sets and leaving bodyweight unweighted", () => {
    const set = (reps: number, weight: number) => ({ reps, weight, mode: 1, rest: 60 });
    const reply: TodayReply = {
      state: 'planned',
      week: { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 1, minutesDone: 0, minutesPlanned: 30 },
      strip: [{ date: '2026-11-25', isToday: true, dot: null }],
      workout: null,
      checkIn: null,
      targetDate: null,
      strength: {
        id: 'legs-1', title: 'Legs and glutes', status: 'today',
        exercises: [
          { id: 201, title: 'Jumping Jack', sets: [set(20, 0)] },
          { id: 202, title: 'Barbell Back Squat', sets: [set(10, 10), set(10, 10), set(8, 10)] },
        ],
      },
    };

    expect(todayViewFromReply(reply, 'km').strength).toEqual({
      title: 'Legs and glutes',
      toDo: true,
      exercises: [
        { title: 'Jumping Jack', detail: '1 × 20' },
        { title: 'Barbell Back Squat', detail: '2 × 10 @ 10 kg, 1 × 8 @ 10 kg' },
      ],
    });
    expect(todayViewFromReply({ ...reply, strength: null }, 'km').strength).toBeNull();
    // A done strength day shows, but neither Skip strength nor Mark done does.
    const done = { ...reply, strength: { ...reply.strength!, status: 'done' as const } };
    expect(todayViewFromReply(done, 'km').strength?.toDo).toBe(false);
  });

  it('shows the goal date while planned and paused, and nothing for a plan without one', () => {
    const week = { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 2, minutesDone: 0, minutesPlanned: 60 };
    const strip = [{ date: '2026-11-25', isToday: true, dot: null as null }];
    const planned = (targetDate: string | null): Extract<TodayReply, { state: 'planned' }> => ({
      state: 'planned', week, strip, workout: null, checkIn: null, targetDate,
    });
    const paused: Extract<TodayReply, { state: 'paused' }> = {
      state: 'paused',
      week,
      strip,
      workout: null,
      targetDate: '2026-12-20',
      paused: { pausedOn: '2026-11-25', week: 2, weeksTotal: 8, planWorkoutsDone: 3, planWorkoutsTotal: 20, streak: 1 },
    };

    expect(todayViewFromReply(planned('2026-12-20'), 'km').goalLabel).toBe('Goal · 20 Dec');
    expect(todayViewFromReply(paused, 'km').goalLabel).toBe('Goal · 20 Dec');
    expect(todayViewFromReply(planned(null), 'km').goalLabel).toBeNull();
  });

  const completed = (result: TodayResult): Extract<TodayReply, { state: 'completed' }> => ({
    state: 'completed',
    week: { number: 2, total: 8, workoutsDone: 1, workoutsTotal: 1, minutesDone: 24, minutesPlanned: 30 },
    strip: [{ date: '2026-11-25', isToday: true, dot: 'done' }],
    workout: {
      id: 'run-42',
      title: 'Easy run',
      sessionType: 'easy_run',
      date: '2026-11-25',
      minutes: 30,
      distanceKm: null,
      why: null,
      status: 'done',
    },
    result,
    checkIn: null,
    targetDate: null,
  });

  it.each([
    // [case, minutes, distanceKm, units, expected meta]
    ['a timed run shows its minutes', 30, null, 'km', '~30 min'],
    ['a run she added by distance shows it in km', null, 5, 'km', '5.0 km'],
    ['a run she added by distance shows it in miles', null, 3.22, 'mi', '2.0 mi'],
  ] as const)("today's run card: %s", (_case, minutes, distanceKm, units, expected) => {
    const reply: TodayReply = {
      state: 'planned',
      week: { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 1, minutesDone: 0, minutesPlanned: 30 },
      strip: [{ date: '2026-11-25', isToday: true, dot: 'today' }],
      workout: {
        id: 'run-7',
        title: 'Added run',
        sessionType: 'easy_run',
        date: '2026-11-25',
        minutes,
        distanceKm,
        why: null,
        status: 'planned',
        adHoc: true,
      },
      checkIn: null,
      targetDate: null,
    };
    expect(todayViewFromReply(reply, units).workout?.metaLabel).toBe(expected);
  });

  it("writes today's finished run in her units, with a dash for what COROS didn't record", () => {
    const run = completed({ distanceKm: 2.04, durationS: 1452, avgPaceSPerKm: 712 });
    const indoor = completed({ distanceKm: null, durationS: 1452 });

    expect(todayViewFromReply(run, 'km').result).toEqual({ distance: '2.0 km', time: '24:12', pace: '11:52 /km' });
    expect(todayViewFromReply(run, 'mi').result).toEqual({ distance: '1.3 mi', time: '24:12', pace: '19:06 /mi' });
    expect(todayViewFromReply(indoor, 'mi').result).toEqual({ distance: '—', time: '24:12', pace: '—' });
  });

  it("shows the coach's post-run line, or the neutral line when an older server sends none", () => {
    const line = '2.04 km in 24:12 at 11:52 /km, the full 30 minutes as planned. Tempo run is tomorrow.';
    const withLine = completed({ distanceKm: 2.04, durationS: 1452, coachMessage: line });
    const withoutLine = completed({ distanceKm: 2.04, durationS: 1452 });

    expect(todayViewFromReply(withLine, 'km').briefing).toBe(line);
    expect(todayViewFromReply(withoutLine, 'km').briefing).toBe(
      'Run saved from your watch. Rest up and recover well before the next one.',
    );
  });

  it("shows a planned run's target in one line and how an easy session should feel", () => {
    type Step = WorkoutStepBlock['steps'][number];
    const step = (kind: 'run' | 'walk', effort: string, durationS: number, band: [number, number] | null): Step => ({
      kind, effort, durationS, hrLow: band ? band[0] : null, hrHigh: band ? band[1] : null,
    });
    const walkRun = (bands: boolean): WorkoutStepBlock[] => [
      { header: 'warmup', repeat: 1, steps: [step('walk', 'easy', 300, bands ? [90, 120] : null)] },
      { header: 'repeat', repeat: 8, steps: [
        step('run', 'easy', 60, bands ? [122, 137] : null), step('walk', 'easy', 120, bands ? [90, 120] : null)] },
      { header: 'cooldown', repeat: 1, steps: [step('walk', 'easy', 300, bands ? [90, 120] : null)] },
    ];
    const intervals: WorkoutStepBlock[] = [
      { header: 'warmup', repeat: 1, steps: [step('walk', 'easy', 300, [90, 120])] },
      { header: 'repeat', repeat: 6, steps: [step('run', 'hard', 60, [148, 162]), step('walk', 'easy', 120, [90, 120])] },
      { header: 'cooldown', repeat: 1, steps: [step('walk', 'easy', 300, [90, 120])] },
    ];
    const reply = (workout: Partial<TodayWorkout>): Extract<TodayReply, { state: 'planned' }> => ({
      state: 'planned',
      week: { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 1, minutesDone: 0, minutesPlanned: 34 },
      strip: [{ date: '2026-11-25', isToday: true, dot: 'today' }],
      workout: {
        id: 'run-1', title: 'Walk/run', sessionType: 'walk_run', date: '2026-11-25', minutes: 34,
        distanceKm: null, why: null, status: 'planned', blocks: walkRun(true), ...workout,
      },
      checkIn: null,
      targetDate: null,
    });
    const card = (workout: Partial<TodayWorkout>) => todayViewFromReply(reply(workout), 'km').workout!;

    // With her bands: each run and walk's length and the run's heart-rate range; the three tips.
    const withBands = card({});
    expect(withBands.target).toBe('Run 1 min at 122–137 bpm · walk 2 min');
    expect(withBands.guidance).toHaveLength(3);

    // Without saved heart-rate values: the effort instead, and no "over the top of the range" tip.
    const withoutBands = card({ blocks: walkRun(false) });
    expect(withoutBands.target).toBe('Run 1 min · easy · walk 2 min');
    expect(withoutBands.guidance).toHaveLength(2);
    expect(withBands.guidance).toEqual(expect.arrayContaining(withoutBands.guidance!));

    // An added run is an easy run too.
    expect(card({ sessionType: 'easy_run', adHoc: true }).guidance).toHaveLength(3);

    // A hard session names its effort and gets no easy-run tips.
    const hard = card({ title: 'Intervals', sessionType: 'intervals', blocks: intervals });
    expect(hard.target).toBe('Run 1 min hard at 148–162 bpm · walk 2 min');
    expect(hard.guidance).toBeNull();

    // Only a run still planned: a missed one gets neither; an older server without blocks gives no target line.
    expect(card({ status: 'missed' })).toMatchObject({ target: null, guidance: null });
    expect(card({ blocks: undefined }).target).toBeNull();
  });
});

describe('todayViewFromSeed', () => {
  it("fills the dev preview's week ring from its own sample week, not a fixed mock value", () => {
    const v = todayViewFromSeed('completed');
    expect(v.progress).toBe(v.overview.workoutsDone / v.overview.workoutsTotal);
  });
});
