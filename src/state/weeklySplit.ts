/**
 * Weekly split choices for onboarding: run days and strength days per week,
 * always leaving at least one rest day. The backend checks the same rules in
 * `backend/weekly_split.py`; change both together.
 */
export const MAX_TRAINING_DAYS = 6;

export type DayChoice = { value: string; label: string };

function choices(from: number, to: number): DayChoice[] {
  const out: DayChoice[] = [];
  for (let n = from; n <= to; n++) out.push({ value: String(n), label: String(n) });
  return out;
}

/** Run days: 1–6. */
export function runDayChoices(): DayChoice[] {
  return choices(1, MAX_TRAINING_DAYS);
}

/** Strength days: 0 up to whatever still leaves a rest day. */
export function strengthDayChoices(runDays: number): DayChoice[] {
  return choices(0, MAX_TRAINING_DAYS - runDays);
}
