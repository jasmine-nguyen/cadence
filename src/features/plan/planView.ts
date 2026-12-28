import type { PlanReply, PlanReplyDay, PlanReplyExtra, StrengthDay } from '@/api/server';
import { calendarDay, dayMonth, goalDateLabel, WEEKDAYS, weekdayAndDate } from '@/state/dates';
import { goalTitle } from '@/state/journey';
import { PlanDay, PlanWeek, SessionStatus, Units } from '@/state/types';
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
  /** ISO date: the first day a run can be moved to. */
  earliestChangeDate: string;
  /**
   * Runs she added, still to do, from today on. Paused Plan lists them: a pause leaves them on the watch, and a tap
   * opens one to skip it.
   */
  addedRunsAhead: AddedRunRow[];
}

/** A run she added, as a paused Plan row. */
export interface AddedRunRow {
  id: string;
  weekday: string;
  date: number;
  title: string;
  meta: string;
}

/** A done run's line, plan or added: "2.0 km · done", else its minutes, else "run". */
function doneLine(distanceKm: number | null | undefined, minutes: string, units: Units): string {
  return `${distanceKm ? formatDistance(distanceKm, units) : minutes || 'run'} · done`;
}

function meta(day: PlanReplyDay, units: Units): string {
  const minutes = day.minutes ? `${day.minutes} min` : '';
  switch (day.status) {
    case 'done':
      return doneLine(day.distanceKm, minutes, units);
    case 'missed':
      return 'missed';
    case 'skipped':
      return 'skipped';
    case 'onhold':
      return 'on hold';
    default:
      return minutes;
  }
}

/** "added · 30 min" for a run or walk she added; a done one reads like a done plan run ("2.0 km · done"). */
function extraMeta(extra: PlanReplyExtra, units: Units): string {
  const minutes = extra.minutes ? `${extra.minutes} min` : '';
  if (extra.status === 'done') {
    return doneLine(extra.distanceKm, minutes, units);
  }
  return ['added', extra.distanceKm ? formatDistance(extra.distanceKm, units) : minutes].filter(Boolean).join(' · ');
}

/** A strength day's line: its exercises' names, else why there are none. */
function strengthMeta(strength: StrengthDay): string {
  if (strength.status === 'skipped') return 'skipped';
  if (strength.status === 'onhold') return 'on hold';
  if (!strength.exercises.length) return 'Strength · exercises not written yet';
  return strength.exercises.map((exercise) => exercise.title).join(', ');
}

/**
 * A plan day, plus the runs outside the plan that day: a rest day with one shows it as its run card, a plan day
 * notes it. A strength day is kept on any day (a run she added, or a run a resume moved, can share its date).
 * `addedRunId` is one she added that isn't done yet; `doneExtraId` the done one a rest day shows. Taps: see `dayTap`.
 */
function planDay(day: PlanReplyDay, units: Units): PlanDay {
  const strength = day.strength
    ? {
        id: day.strength.id,
        title: day.strength.title,
        meta: strengthMeta(day.strength),
        status: day.strength.status,
        canMarkDone: day.strength.canMarkDone,
      }
    : undefined;
  const base = { ...weekdayAndDate(day.date), id: day.id ?? null, strength };
  const [first] = day.extras;
  const addedRunId = day.extras.find((e) => e.status !== 'done')?.id;
  if (day.kind === 'rest') {
    if (!first) return { ...base, type: 'rest', title: '', meta: '', status: day.status };
    return {
      ...base,
      type: first.type === 'walk' ? 'walk' : 'run',
      title: first.title,
      meta: extraMeta(first, units),
      status: first.status,
      addedRunId,
      doneExtraId: first.status === 'done' ? first.id : undefined,
    };
  }
  const planMeta = meta(day, units);
  return {
    ...base,
    type: day.kind,
    title: day.title ?? '',
    // "extra", not "added": a done extra can be a stray run the nightly check saved.
    meta: first ? [planMeta, first.type === 'walk' ? '+ added walk' : '+ extra run'].filter(Boolean).join(' · ') : planMeta,
    status: day.status,
    addedRunId,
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
    pastTarget: reply.pastTarget,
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
    earliestChangeDate: reply.earliestChangeDate,
    addedRunsAhead: reply.weeks.flatMap((week) =>
      week.days.flatMap((day) =>
        day.extras
          // Done extras are on Activities; an earlier one still planned can't be skipped any more.
          .filter((extra) => extra.status !== 'done' && day.date >= reply.today)
          .map((extra) => {
            const d = calendarDay(day.date);
            return { id: extra.id, weekday: WEEKDAYS[d.getDay()], date: d.getDate(), title: extra.title, meta: extraMeta(extra, units) };
          }),
      ),
    ),
  };
}

/** Paused Plan's on-hold rows: the week's plan runs not yet over (a run she added on a rest day isn't on hold). */
export function onHoldDays(days: PlanDay[]): PlanDay[] {
  return days.filter((d) => d.type !== 'rest' && d.id !== null && !isClosed(d.status));
}

/** Which of Plan's week tabs shows plan week `weekNumber` (Today's "Week N"); null when there's none. */
export function weekTabIndex(weeks: PlanWeek[], weekNumber: number): number | null {
  const i = weeks.findIndex((w) => w.index === weekNumber);
  return i === -1 ? null : i;
}

/** A run that's over: done, missed or skipped. */
export function isClosed(status: SessionStatus): boolean {
  return status === 'done' || status === 'missed' || status === 'skipped';
}

/**
 * Whether a day's run can be picked up and moved: a plan run still to do, not done, missed, skipped or on hold.
 * A run she added isn't: a tap opens it instead.
 */
export function draggable(day?: PlanDay): boolean {
  return (
    !!day &&
    !day.addedRunId &&
    day.type !== 'rest' &&
    !isClosed(day.status) &&
    day.status !== 'onhold'
  );
}

/**
 * What to send when the run in row `from` is dropped on row `to`: the run's id and the new ISO date (the server
 * swaps it with a run already there), or null for a drop the server would refuse. Every resulting date must be on
 * or after `earliestChangeDate`, and a done, missed or skipped day, or one with a run she added or a strength day, can't
 * take a run.
 */
export function dropMove(
  days: PlanDay[],
  from: number,
  to: number,
  earliestChangeDate: string,
): { workoutId: string; date: string } | null {
  const source = days[from];
  const target = days[to];
  if (from === to || !draggable(source) || !source.id || !source.isoDate || !target?.isoDate) return null;
  if (target.isoDate < earliestChangeDate || isClosed(target.status)) return null;
  if (target.addedRunId || target.strength) return null;
  // A swap puts the target's run on the source's day, which must be late enough for the watch too.
  if (target.type !== 'rest' && source.isoDate < earliestChangeDate) return null;
  return { workoutId: source.id, date: target.isoDate };
}
