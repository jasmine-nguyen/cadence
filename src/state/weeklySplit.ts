/**
 * Run- and strength-day choices for onboarding. The backend checks the same rules in
 * `backend/weekly_split.py`; change both together.
 */
/** More than 4 run days can't avoid three runs in a row week after week, which the backend refuses. */
export const MAX_RUN_DAYS = 4;
/** Run + strength days: at least one rest day. */
export const MAX_TRAINING_DAYS = 6;

export type DayChoice = { value: string; label: string };

function choices(from: number, to: number): DayChoice[] {
  const out: DayChoice[] = [];
  for (let n = from; n <= to; n++) out.push({ value: String(n), label: String(n) });
  return out;
}

/** Run days: 1–4. */
export function runDayChoices(): DayChoice[] {
  return choices(1, MAX_RUN_DAYS);
}

/** Strength days: `from` (0 when building a plan) up to what leaves a rest day after `runDays`. */
export function strengthDayChoices(runDays: number, from = 0): DayChoice[] {
  return choices(from, MAX_TRAINING_DAYS - runDays);
}

/**
 * The most run days that leave room for a full-size leg day in a repeating week: a day with no run on it or either
 * side. With more (never three runs in a row), every free day has a run beside it, so a leg day only goes between
 * easy runs or walk-runs, kept light (`run_allowed_beside_leg_day` in `backend/plan_validation.py`).
 */
export const MAX_RUN_DAYS_WITH_LEGS = 3;

/** Whether `runDays` leaves no room for a full-size leg day. */
export function noRoomForLegDay(runDays: number): boolean {
  return runDays > MAX_RUN_DAYS_WITH_LEGS;
}

/** A strength session's length in minutes (`STRENGTH_SESSION_MINUTES` in `backend/weekly_split.py`). */
const STRENGTH_SESSION_MINUTES = [20, 30, 45];
export const DEFAULT_STRENGTH_SESSION_MINUTES = 30;

/** Strength session lengths: "20 min", "30 min", "45 min". */
export function sessionMinuteChoices(): DayChoice[] {
  return STRENGTH_SESSION_MINUTES.map((n) => ({ value: String(n), label: `${n} min` }));
}
