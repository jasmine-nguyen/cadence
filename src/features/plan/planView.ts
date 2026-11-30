import type { PlanReply, PlanReplyDay } from '@/api/server';
import { calendarDay, dayMonth, WEEKDAYS } from '@/state/dates';
import { goalTitle } from '@/state/journey';
import { PlanDay, PlanWeek, Units } from '@/state/types';
import { formatDistance } from '@/state/units';

/** What the Plan tab shows, from the server's reply. */
export interface PlanView {
  goalTitle: string;
  paused: boolean;
  /** "25 Nov"; null when not paused or no pause date was saved. */
  pausedOnLabel: string | null;
  /** Into `weeks`: the week holding today. */
  currentWeekIndex: number;
  tiles: {
    weeks: { done: number; total: number };
    sessions: { done: number; total: number };
    minutes: { done: number; total: number };
  };
  /** Every week of the reply: after a resume there can be more than the plan's planned weeks. */
  weeks: PlanWeek[];
  /** ISO date: the first day a run can be moved to. */
  earliestMoveDate: string;
}

function meta(day: PlanReplyDay, units: Units): string {
  const minutes = day.minutes ? `${day.minutes} min` : '';
  switch (day.status) {
    case 'done':
      return `${day.distanceKm ? formatDistance(day.distanceKm, units) : minutes || 'run'} · done`;
    case 'skipped':
      return 'missed';
    case 'onhold':
      return 'on hold';
    default:
      return minutes;
  }
}

function planDay(day: PlanReplyDay, units: Units): PlanDay {
  const d = calendarDay(day.date);
  return {
    weekday: WEEKDAYS[d.getDay()],
    date: d.getDate(),
    type: day.kind,
    title: day.title ?? '',
    meta: day.kind === 'rest' ? '' : meta(day, units),
    status: day.status,
    id: day.id ?? null,
    isoDate: day.date,
  };
}

/** One pip per day; the final week's last run is the goal (a trophy) until it's done. */
function pips(days: PlanReplyDay[], goalWeek: boolean): PlanWeek['pips'] {
  const lastSession = goalWeek ? Math.max(...days.map((d, i) => (d.kind !== 'rest' ? i : -1))) : -1;
  return days.map((day, i) => {
    if (day.kind === 'rest') return 'rest';
    if (day.status === 'done') return 'done';
    if (i === lastSession) return 'goal';
    return day.status === 'today' ? 'today' : 'upcoming';
  });
}

/** The Plan tab's view, with done-day distances in her units. */
export function toPlanView(reply: PlanReply, units: Units): PlanView {
  const paused = reply.status === 'paused';
  const last = reply.weeks.length;
  const { totals } = reply;
  return {
    goalTitle: goalTitle(reply.goalType),
    paused,
    pausedOnLabel: paused && reply.pausedOn ? dayMonth(reply.pausedOn) : null,
    currentWeekIndex: reply.currentWeek - 1,
    tiles: {
      weeks: { done: totals.weeksDone, total: last },
      sessions: { done: totals.sessionsDone, total: totals.sessionsTotal },
      minutes: { done: totals.minutesDone, total: totals.minutesPlanned },
    },
    weeks: reply.weeks.map((week) => ({
      index: week.number,
      title: week.title ?? '',
      chip: week.number === reply.currentWeek && !paused ? 'inprogress' : week.number === last ? 'goal' : undefined,
      pips: pips(week.days, week.number === last),
      days: week.days.map((day) => planDay(day, units)),
    })),
    earliestMoveDate: reply.earliestMoveDate,
  };
}

/** Whether a day's run can be picked up and moved: a run still to do, not done, missed or on hold. */
export function draggable(day?: PlanDay): boolean {
  return !!day && day.type !== 'rest' && day.status !== 'done' && day.status !== 'skipped' && day.status !== 'onhold';
}

/**
 * What to send when the run in row `from` is dropped on row `to`: the run's id and the new ISO date (the server
 * swaps it with a run already there), or null for a drop the server would refuse. Every resulting date must be on
 * or after `earliestMoveDate`, and a done or missed day can't take a run.
 */
export function dropMove(
  days: PlanDay[],
  from: number,
  to: number,
  earliestMoveDate: string,
): { workoutId: string; date: string } | null {
  const source = days[from];
  const target = days[to];
  if (from === to || !draggable(source) || !source.id || !source.isoDate || !target?.isoDate) return null;
  if (target.isoDate < earliestMoveDate || target.status === 'done' || target.status === 'skipped') return null;
  // A swap puts the target's run on the source's day, which must be late enough for the watch too.
  if (target.type !== 'rest' && source.isoDate < earliestMoveDate) return null;
  return { workoutId: source.id, date: target.isoDate };
}
