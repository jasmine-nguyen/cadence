import type { MenstrualFlowSample } from '@/health/periodHealth';
import { addIsoDays } from '@/state/dates';

/** Starts this close (days) are one period, as the server matches a hand-logged start to a Health one. */
const SAME_PERIOD_DAYS = 7;

/** `later` (ISO, on or after `earlier`) is more than a week after it: another period. */
const apart = (earlier: string, later: string) => later > addIsoDays(earlier, SAME_PERIOD_DAYS);

/**
 * Her period starts from Health's flow entries, newest first, each once, only from `earliestDay` (ISO) on.
 * Health keeps one entry per day, not a list of periods: a day she marked as the cycle's start is a start; a run of
 * flow days with no marked day starts on its first day; "none" is no flow. Starts within a week of each other are
 * one period, kept as the marked day, else the earlier. A period that began before `earliestDay` is dropped, never
 * sent as a start at the edge: read further back than `earliestDay` so it's seen.
 */
export function healthPeriodStarts(samples: MenstrualFlowSample[], earliestDay: string): string[] {
  const flowDays = [...new Set(samples.filter((s) => s.flow !== 'none').map((s) => s.day))].sort();
  const marked = new Set(samples.filter((s) => s.flow !== 'none' && s.cycleStart).map((s) => s.day));

  // A run's first day counts only when nothing in the run is marked.
  const candidates = new Set(marked);
  let runStart: string | null = null;
  let runMarked = false;
  flowDays.forEach((day, i) => {
    if (i === 0 || apart(flowDays[i - 1], day)) {
      if (runStart && !runMarked) candidates.add(runStart);
      runStart = day;
      runMarked = false;
    }
    runMarked ||= marked.has(day);
  });
  if (runStart && !runMarked) candidates.add(runStart);

  const starts: string[] = [];
  for (const day of [...candidates].sort()) {
    const last = starts[starts.length - 1];
    if (last === undefined || apart(last, day)) starts.push(day);
    else if (!marked.has(last) && marked.has(day)) starts[starts.length - 1] = day;
  }
  return starts.filter((day) => day >= earliestDay).reverse();
}
