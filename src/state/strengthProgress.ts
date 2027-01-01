/** Text and bars for Insights' Strength card, from the server's numbers (kg, never her Units setting). */

import type { StrengthGain, StrengthProgress } from '@/api/server';
import { MONTHS, dayMonth } from '@/state/dates';

const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? '' : 's'}`;

/** "1,240 kg lifted": a session's or period's volume, whole kg. */
export const kgLifted = (volumeKg: number) => `${Math.round(volumeKg).toLocaleString('en-AU')} kg lifted`;

/** "Seated row: 4 → 6 kg in 8 weeks"; same weight: "10 → 14 reps at 4 kg"; bodyweight: "10 → 14 reps". */
export function gainLine(gain: StrengthGain): string {
  const { from, to } = gain;
  const change =
    from.weightKg !== to.weightKg
      ? `${from.weightKg} → ${to.weightKg} kg`
      : `${from.reps} → ${to.reps} reps${to.weightKg ? ` at ${to.weightKg} kg` : ''}`;
  return `${gain.title}: ${change} in ${plural(gain.weeks, 'week')}`;
}

/** What the card still needs before a gain can show. */
export function needsLine(sessionsNeeded: number): string {
  return `Progress shows after ${sessionsNeeded} more ${sessionsNeeded === 1 ? 'session' : 'sessions'} of the same exercise`;
}

/** Enough sessions, nothing above her first yet: never a failure. */
export function noGainLine(): string {
  return 'Keep going: gains show as your weights or reps go up';
}

/** "2 sessions this week · 1,240 kg lifted". */
export function strengthHeadline(data: Pick<StrengthProgress, 'sessionsThisWeek' | 'volumeKgThisWeek'>): string {
  if (data.sessionsThisWeek === 0) return 'No strength sessions yet this week';
  const sessions = `${plural(data.sessionsThisWeek, 'session')} this week`;
  return data.volumeKgThisWeek > 0 ? `${sessions} · ${kgLifted(data.volumeKgThisWeek)}` : sessions;
}

export type ChartPeriod = StrengthProgress['weeks'][number] | StrengthProgress['months'][number];

export interface ChartBar {
  /** 0..1 of the biggest period; all 0 with none lifted. */
  height: number;
  /** "30 Nov" (the week's Monday) or "Dec". */
  label: string;
  /** "2 sessions", "1 session", or "—" with none. */
  caption: string;
}

const PERIOD_LABELS: Record<'weeks' | 'months', (period: ChartPeriod) => string> = {
  weeks: (period) => ('start' in period ? dayMonth(period.start) : ''),
  months: (period) => ('month' in period ? MONTHS[Number(period.month.slice(5, 7)) - 1] : ''),
};

/** "Best set: 6 kg × 10"; bodyweight: "Best set: 14 reps". */
export function bestSetLine(best: { weightKg: number; reps: number }): string {
  return `Best set: ${best.weightKg ? `${best.weightKg} kg × ${best.reps}` : `${best.reps} reps`}`;
}

/** The exercise page's chart shows this many of her latest sessions. */
export const HISTORY_BARS = 8;

/**
 * The exercise page's chart: each of her latest sessions' best set, oldest first, as a bar of its weight (of the
 * heaviest shown) with the date and the set under it; a bodyweight exercise's bars are its reps.
 */
export function historyBars(points: { date: string; weightKg: number; reps: number }[]): ChartBar[] {
  const shown = points.slice(-HISTORY_BARS);
  const byWeight = shown.some((point) => point.weightKg > 0);
  const value = (point: (typeof shown)[number]) => (byWeight ? point.weightKg : point.reps);
  const max = Math.max(0, ...shown.map(value));
  return shown.map((point) => ({
    height: max > 0 ? value(point) / max : 0,
    label: dayMonth(point.date),
    caption: byWeight && point.weightKg ? `${point.weightKg} kg × ${point.reps}` : plural(point.reps, 'rep'),
  }));
}

export function chartBars(periods: ChartPeriod[], kind: 'weeks' | 'months'): ChartBar[] {
  const max = Math.max(0, ...periods.map((period) => period.volumeKg));
  return periods.map((period) => ({
    height: max > 0 ? period.volumeKg / max : 0,
    label: PERIOD_LABELS[kind](period),
    caption: period.sessions ? plural(period.sessions, 'session') : '—',
  }));
}
