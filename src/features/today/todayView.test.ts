import { strengthSet } from '@/test-support/strengthSets';
import type { CheckInState, TodayReply, TodayResult, TodayWorkout } from '@/api/server';
import { RUN_FEEL_TIPS } from '@/features/workout/runTarget';
import { walkRunBlocks } from '@/test-support/workoutSteps';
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
      checkIn: null, easeOffer: false,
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
      easeOffer: false,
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
      checkIn: null, easeOffer: false,
      targetDate: null,
    };
    expect(todayViewFromReply(reply, 'km').progress).toBe(0);
  });

  it("shows today's strength day with each exercise's sets, grouping equal sets and leaving bodyweight unweighted", () => {
    const reply: TodayReply = {
      state: 'planned',
      week: { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 1, minutesDone: 0, minutesPlanned: 30 },
      strip: [{ date: '2026-11-25', isToday: true, dot: null }],
      workout: null,
      checkIn: null, easeOffer: false,
      targetDate: null,
      strength: {
        id: 'legs-1', title: 'Legs and glutes', status: 'today',
        exercises: [
          { id: 201, title: 'Jumping Jack', sets: [strengthSet(20, 0)] },
          { id: 202, title: 'Barbell Back Squat', sets: [strengthSet(10, 10), strengthSet(10, 10), strengthSet(8, 10)] },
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
      state: 'planned', week, strip, workout: null, checkIn: null, easeOffer: false, targetDate,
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
    checkIn: null, easeOffer: false,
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
      checkIn: null, easeOffer: false,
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

  // [A1] Today stops asking how it felt once rated: a five-step rating, or only the old `felt` from a server mid-release.
  it.each([
    ['not rated', {}, false],
    ['rated on the five-step scale', { effortRating: 'very_light' }, true],
    ['rated, from a server that sends only the old rating', { felt: 'easy' }, true],
  ] as const)('counts the run as rated when %s', (_case, rating, rated) => {
    expect(todayViewFromReply(completed({ distanceKm: 2.04, durationS: 1452, ...rating }), 'km').rated).toBe(rated);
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

  it("shows a planned run's target line and, for an easy session, how it should feel", () => {
    const reply = (workout: Partial<TodayWorkout>): Extract<TodayReply, { state: 'planned' }> => ({
      state: 'planned',
      week: { number: 2, total: 8, workoutsDone: 0, workoutsTotal: 1, minutesDone: 0, minutesPlanned: 34 },
      strip: [{ date: '2026-11-25', isToday: true, dot: 'today' }],
      workout: {
        id: 'run-1', title: 'Walk-run', sessionType: 'walk_run', date: '2026-11-25', minutes: 34,
        distanceKm: null, why: null, status: 'planned', blocks: walkRunBlocks(), easySession: true, ...workout,
      },
      checkIn: null, easeOffer: false,
      targetDate: null,
    });
    const card = (workout: Partial<TodayWorkout>) => todayViewFromReply(reply(workout), 'km').workout!;

    expect(card({})).toMatchObject({ target: 'Run 1 min at 122–137 bpm · walk 2 min', guidance: { tips: RUN_FEEL_TIPS } });
    // A hard session keeps its target line but gets no easy-run tips.
    expect(card({ easySession: false })).toMatchObject({ target: expect.any(String), guidance: null });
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

  it("builds the dev preview's target line and tips from its sample steps, as a real run's are", () => {
    const v = todayViewFromSeed('planned');
    expect(v.workout?.target).toMatch(/^Run .* at 122–137 bpm · walk 1 min · Run .* at 122–137 bpm · walk 1 min 30 s$/);
    expect(v.workout?.guidance).toEqual({ tips: RUN_FEEL_TIPS, note: null });
  });
});
