/** Text and bar heights the Insights cards build from the server's numbers. */

export type DeltaDirection = 'up' | 'down' | 'none';

/**
 * Weekly volume vs last week: "+38% vs last wk" / "−12% vs last wk". `deltaPct` is null when either
 * week has no runs: "No runs yet this week" when this week has none, else "none last wk".
 */
export function volumeDelta(
  km: number,
  deltaPct: number | null,
): { label: string; direction: DeltaDirection } {
  if (km === 0) return { label: 'No runs yet this week', direction: 'none' };
  if (deltaPct === null) return { label: 'none last wk', direction: 'none' };
  if (deltaPct === 0) return { label: 'same as last wk', direction: 'none' };
  return deltaPct > 0
    ? { label: `+${deltaPct}% vs last wk`, direction: 'up' }
    : { label: `−${-deltaPct}% vs last wk`, direction: 'down' };
}

/** At or above this share of easy running the week counts as kept easy (the 80/20 guideline). */
export const EASY_SHARE_GOOD = 80;

export function easyNote(pct: number): string {
  return pct >= EASY_SHARE_GOOD ? 'Kept easy — nice' : 'A bit hard — ease off';
}

export type Readiness = 'good_to_go' | 'take_it_easy' | null;
export type ReadinessTone = 'good' | 'caution' | 'muted';

/** The recovery pill; null readiness (no watch data today or yesterday) gets a muted "No recent data". */
export function readinessLabel(readiness: Readiness): { label: string; tone: ReadinessTone } {
  if (readiness === 'good_to_go') return { label: 'Good to go', tone: 'good' };
  if (readiness === 'take_it_easy') return { label: 'Take it easy', tone: 'caution' };
  return { label: 'No recent data', tone: 'muted' };
}

/** Each week's distance as a share (0..1) of the biggest week; all zeros when there's none. */
export function volumeBars(weeks: number[]): number[] {
  const max = Math.max(...weeks);
  return weeks.map((km) => (max > 0 ? km / max : 0));
}
