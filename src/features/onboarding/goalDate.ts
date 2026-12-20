import { fetchGoalDateEstimate, type GoalDateEstimate, type PlanGenerationStart } from '@/api/server';
import { calendarDay, dayMonth, isoDate } from '@/state/dates';
import { progressionTitle } from '@/state/planProgression';

export type GoalDateOptionKind = 'move' | 'faster' | 'keep';

export interface GoalDateOption {
  kind: GoalDateOptionKind;
  label: string;
}

export interface GoalDateNote {
  message: string;
  options: GoalDateOption[];
}

/** Each Sunday she can pick as her goal date: from the plan's first week's Sunday to the latest the server takes. */
export function sundayChoices(startDate: string, latestTargetDate: string): string[] {
  const sundays: string[] = [];
  const day = calendarDay(startDate);
  day.setDate(day.getDate() + ((7 - day.getDay()) % 7)); // week 1's Sunday (startDate is week 1's Monday)
  for (; isoDate(day) <= latestTargetDate; day.setDate(day.getDate() + 7)) sundays.push(isoDate(day));
  return sundays;
}

/** True when her picked date is one the server still takes: on or after the plan's start, up to the latest. */
export function goalDateInRange(targetDate: string, estimate: GoalDateEstimate): boolean {
  return targetDate >= estimate.startDate && targetDate <= estimate.latestTargetDate;
}

/**
 * The estimate with her date left out, for its start and latest date: when the server refuses a body with a date
 * (400), most likely the plan's start has moved past it (a Sunday after 21:00), and this says whether it has.
 */
export function estimateWithoutDate(body: PlanGenerationStart): Promise<GoalDateEstimate> {
  return fetchGoalDateEstimate({ ...body, goal: { ...body.goal, targetDate: null } });
}

const weeks = (n: number) => (n === 1 ? '1 week' : `${n} weeks`);

/**
 * Step 3's note when her pace wouldn't be ready by her goal date, with the choices that can help; null with no date
 * or one the pace makes. The estimate is the server's (`POST /plan/estimate`): the app holds no pace rules.
 */
export function goalDateNote(estimate: GoalDateEstimate, targetDate: string | null | undefined): GoalDateNote | null {
  if (!targetDate || estimate.fits) return null;
  const { readyBy, faster } = estimate;
  const message = readyBy
    ? `At this pace you'd be ready around ${dayMonth(readyBy)}, ${weeks(estimate.weeksLate)} after your goal date.`
    : "At this pace you'd need more than 26 weeks, so you wouldn't be ready by your goal date.";
  const options: GoalDateOption[] = [];
  if (readyBy) options.push({ kind: 'move', label: `Move the date to ${dayMonth(readyBy)}` });
  if (faster) options.push({ kind: 'faster', label: `Go faster: ${progressionTitle(faster.progression)}` });
  options.push({ kind: 'keep', label: 'Keep the date' });
  return { message, options };
}
