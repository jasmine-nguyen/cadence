/** Text and bar heights the Insights cards build from the server's numbers. */

import type { InsightsReply } from '@/api/server';
import type { Units } from '@/state/types';
import { formatShoeDistance, formatShortDistance, formatShortUnits, shortDistanceInUnits } from '@/state/units';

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

export type Consistency = InsightsReply['consistency'];

/**
 * Which Consistency card to show: locked without a plan, "none" when the plan has no runs this week (built
 * mid-week, starting next Monday, or every run skipped), "first" once her first plan run is done this week.
 */
export function consistencyCard(consistency: Consistency): 'locked' | 'none' | 'first' | 'full' {
  if (!consistency.dataReady) return 'locked';
  if (consistency.total === 0) return 'none';
  return consistency.doneInPlan === 1 && consistency.done === 1 ? 'first' : 'full';
}

export type Tone = 'good' | 'caution' | 'muted';

/** At or above this share of easy running the week counts as kept easy (the 80/20 guideline). */
const EASY_SHARE_GOOD = 80;

export function easyNote(pct: number): { label: string; tone: Tone } {
  return pct >= EASY_SHARE_GOOD
    ? { label: 'Kept easy — nice', tone: 'good' }
    : { label: 'A bit hard — ease off', tone: 'caution' };
}

export type EasyEffort = InsightsReply['easyEffort'];

/** Easy effort's text with no share: no heart-rate values can't fill on the next run; no reason (an older server) is no runs. */
export function easyLockedNote(easyEffort: EasyEffort): string {
  return !easyEffort.dataReady && easyEffort.reason === 'no_heart_rate'
    ? 'Needs your heart-rate values to show easy effort'
    : 'No easy runs yet this week';
}

export type Recovery = Extract<InsightsReply['recovery'], { dataReady: true }>;

/** The recovery pill; null readiness (no watch data today or yesterday) gets a muted "No recent data". */
export function readinessLabel(readiness: Recovery['readiness']): { label: string; tone: Tone } {
  if (readiness === 'good_to_go') return { label: 'Good to go', tone: 'good' };
  if (readiness === 'take_it_easy') return { label: 'Take it easy', tone: 'caution' };
  return { label: 'No recent data', tone: 'muted' };
}

/** Each week's distance as a share (0..1) of the biggest week; all zeros when there's none. */
export function volumeBars(weeks: number[]): number[] {
  const max = Math.max(...weeks);
  return weeks.map((km) => (max > 0 ? km / max : 0));
}

/** From this share of her Settings limit the shoe card turns gold. */
export const SHOE_NUDGE_SHARE = 0.85;

export type ShoeView = { pct: number; tone: Exclude<Tone, 'muted'>; label: string };

/** The shoe card: bar share (capped at 1), colour and "82 km / 500 km · plenty of life left" in her units. */
export function shoeCard(km: number, thresholdKm: number, units: Units): ShoeView {
  const share = thresholdKm > 0 ? km / thresholdKm : 0; // no limit saved: no nudge
  const note =
    share >= 1 ? 'time to replace' : share >= SHOE_NUDGE_SHARE ? 'time to replace soon' : 'plenty of life left';
  return {
    pct: Math.min(1, share),
    tone: share >= SHOE_NUDGE_SHARE ? 'caution' : 'good',
    label: `${formatShoeDistance(km, units)} / ${formatShoeDistance(thresholdKm, units)} · ${note}`,
  };
}

export type Benchmark = Extract<InsightsReply['benchmark'], { dataReady: true }>;

/**
 * The benchmark card: "780 m" / "853 yd", and the change since her previous result ("+40 m" / "−22 yd").
 * The change is rounded once in her units, and both its text and up or down come from that number,
 * so a change that rounds to 0 reads "same".
 */
export function benchmarkCard(
  benchmark: Benchmark,
  units: Units,
): { value: string; delta: string; direction: DeltaDirection } {
  const value = formatShortDistance(benchmark.metres, units);
  if (benchmark.previousMetres === null) return { value, delta: 'first result', direction: 'none' };
  const diff = shortDistanceInUnits(benchmark.metres - benchmark.previousMetres, units);
  if (diff === 0) return { value, delta: 'same as last time', direction: 'none' };
  const text = formatShortUnits(Math.abs(diff), units);
  return diff > 0 ? { value, delta: `+${text}`, direction: 'up' } : { value, delta: `−${text}`, direction: 'down' };
}
