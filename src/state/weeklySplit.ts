/**
 * Run-day choices for onboarding. The backend checks the same rules in
 * `backend/weekly_split.py`; change both together.
 */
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
