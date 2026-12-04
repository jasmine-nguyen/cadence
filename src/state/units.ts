import { Units } from './types';

/** Distances and paces in her Units setting. Stored values stay km; only the text converts. */

export const KM_PER_MILE = 1.609344;

const METRES_PER_YARD = 0.9144;

const perUnit = (km: number, units: Units) => (units === 'mi' ? km / KM_PER_MILE : km);

/** Seconds as "24:12", or "1:04:12" from an hour. */
export function formatClock(seconds: number): string {
  const s = Math.round(seconds);
  const mmss = `${Math.floor((s % 3600) / 60)}:${String(s % 60).padStart(2, '0')}`;
  return s >= 3600 ? `${Math.floor(s / 3600)}:${mmss.padStart(5, '0')}` : mmss;
}

/** The number alone, "2.0" (km) / "1.3" (mi), for screens that style the unit apart. */
export function distanceValue(km: number, units: Units): string {
  return perUnit(km, units).toFixed(1);
}

/** "2.0 km" / "1.3 mi". */
export function formatDistance(km: number, units: Units): string {
  return `${distanceValue(km, units)} ${units}`;
}

/** A distance she picked in her units, as km for the server (2 dp, e.g. 2 mi → 3.22). */
export function kmFromUnits(value: number, units: Units): number {
  return Math.round((units === 'mi' ? value * KM_PER_MILE : value) * 100) / 100;
}

/** "11:52 /km" / "19:06 /mi". */
export function formatPace(secondsPerKm: number, units: Units): string {
  return `${formatClock(units === 'mi' ? secondsPerKm * KM_PER_MILE : secondsPerKm)} /${units}`;
}

/** Whole numbers for shoe distances: "500 km" / "311 mi" / "2,000 km". */
export function formatShoeDistance(km: number, units: Units): string {
  return `${Math.round(perUnit(km, units)).toLocaleString('en-US')} ${units}`;
}

/** Metres as a whole number of metres, or of yards with Miles: the one rounding for short distances. */
export function shortDistanceInUnits(metres: number, units: Units): number {
  return Math.round(units === 'mi' ? metres / METRES_PER_YARD : metres);
}

/** A whole number of metres or yards (from `shortDistanceInUnits`) as "780 m" / "1,312 yd". */
export function formatShortUnits(value: number, units: Units): string {
  return `${value.toLocaleString('en-US')} ${units === 'mi' ? 'yd' : 'm'}`;
}

/** Short distances in whole metres or yards: "780 m" / "853 yd" / "1,200 m". */
export function formatShortDistance(metres: number, units: Units): string {
  return formatShortUnits(shortDistanceInUnits(metres, units), units);
}
