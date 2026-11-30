import type { CheckInState, TodayReply, TodayResult } from '@/api/server';
import { todayViewFromReply } from '@/features/today/todayView';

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
        why: null,
        status: 'planned',
      },
      checkIn: null,
      targetDate: null,
    };
    expect(todayViewFromReply(reply, 'km').workout).toMatchObject({ id: 'run-42', title: 'Easy run' });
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

  it("writes today's finished run in her units, with a dash for what COROS didn't record", () => {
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
        why: null,
        status: 'done',
      },
      result,
      checkIn: null,
      targetDate: null,
    });
    const run = completed({ distanceKm: 2.04, durationS: 1452, avgPaceSPerKm: 712 });
    const indoor = completed({ distanceKm: null, durationS: 1452 });

    expect(todayViewFromReply(run, 'km').result).toEqual({ distance: '2.0 km', time: '24:12', pace: '11:52 /km' });
    expect(todayViewFromReply(run, 'mi').result).toEqual({ distance: '1.3 mi', time: '24:12', pace: '19:06 /mi' });
    expect(todayViewFromReply(indoor, 'mi').result).toEqual({ distance: '—', time: '24:12', pace: '—' });
  });
});
