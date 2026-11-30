import type { TodayReply, TodayResult } from '@/api/server';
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
    };
    expect(todayViewFromReply(reply, 'km').workout).toMatchObject({ id: 'run-42', title: 'Easy run' });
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
      why: null,
      status: 'done',
    },
    result,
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
});
