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

/** Each week's distance as a share (0..1) of the biggest week; all zeros when there's none. */
export function volumeBars(weeks: number[]): number[] {
  const max = Math.max(...weeks);
  return weeks.map((km) => (max > 0 ? km / max : 0));
}
