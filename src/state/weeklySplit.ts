/**
 * Weekly split choices for onboarding: run days and strength days per week,
 * always leaving at least one rest day. The backend checks the same rules in
 * `backend/weekly_split.py`; change both together.
 */
export const MAX_TRAINING_DAYS = 6;
/** More than 4 run days can't avoid three runs in a row week after week, which the backend refuses. */
export const MAX_RUN_DAYS = 4;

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

/** Strength days: 0 up to whatever still leaves a rest day. */
export function strengthDayChoices(runDays: number): DayChoice[] {
  return choices(0, MAX_TRAINING_DAYS - runDays);
}
