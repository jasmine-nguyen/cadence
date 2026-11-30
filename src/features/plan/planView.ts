import type { PlanReply, PlanReplyDay } from '@/api/server';
import { calendarDay, dayMonth, goalDateLabel, WEEKDAYS } from '@/state/dates';
import { goalTitle } from '@/state/journey';
import { PlanDay, PlanWeek, Units } from '@/state/types';
import { formatDistance } from '@/state/units';

/** What the Plan tab shows, from the server's reply. */
export interface PlanView {
  goalTitle: string;
  paused: boolean;
  /** "25 Nov"; null when not paused or no pause date was saved. */
  pausedOnLabel: string | null;
  /** "Goal · 20 Dec"; null without a goal date. */
  goalLabel: string | null;
  /** Some runs now fall after the goal date: the screen says so. */
  pastTarget: boolean;
  /** Into `weeks`: the week holding today. */
  currentWeekIndex: number;
  tiles: {
    weeks: { done: number; total: number };
    sessions: { done: number; total: number };
    minutes: { done: number; total: number };
  };
  /** Every week of the reply: after a resume there can be more than the plan's planned weeks. */
  weeks: PlanWeek[];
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
    goalLabel: goalDateLabel(reply.targetDate),
    pastTarget: !!reply.targetDate && reply.pastTarget,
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
  };
}
