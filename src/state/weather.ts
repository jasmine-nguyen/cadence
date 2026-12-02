/** The run's forecast as Today's chip and Workout Detail's card. Temperatures are always °C. */
import type { ComponentType } from 'react';
import type { WeatherCondition, WeatherReply } from '@/api/server';
import { Cloud, CloudLightning, CloudRain, CloudSnow, CloudSun, Sun } from '@/components/icons';

const RAIN_LIKELY_PERCENT = 50;
const HOT_C = 30;

type IconProps = { size?: number; color?: string; strokeWidth?: number };

const CONDITION_ICONS: Record<WeatherCondition, ComponentType<IconProps>> = {
  clear: Sun,
  'partly-cloudy': CloudSun,
  cloudy: Cloud,
  fog: Cloud,
  drizzle: CloudRain,
  rain: CloudRain,
  snow: CloudSnow,
  storm: CloudLightning,
};

/** The glyph for a condition. */
export function conditionIcon(condition: WeatherCondition): ComponentType<IconProps> {
  return CONDITION_ICONS[condition];
}

/** "13°". */
export function weatherChip(w: WeatherReply): string {
  return `${w.tempC}°`;
}

/** 'HH:MM' as "6pm" or "6:30am". */
function hourLabel(time: string): string {
  const [hours, minutes] = time.split(':').map(Number);
  const hour12 = hours % 12 || 12;
  const suffix = hours < 12 ? 'am' : 'pm';
  return minutes ? `${hour12}:${String(minutes).padStart(2, '0')}${suffix}` : `${hour12}${suffix}`;
}

/** Conservative: storms first, then rain, then heat. Rain or drizzle is never "good to go". */
function readiness(w: WeatherReply): string {
  if (w.condition === 'storm') return 'storms likely';
  if (w.rainChance >= RAIN_LIKELY_PERCENT) return 'rain likely';
  if (w.condition === 'rain' || w.condition === 'drizzle') return `${w.condition} possible`;
  if (w.tempC >= HOT_C) return 'hot · take it easy';
  return 'good to go';
}

/** Workout Detail's card: "13° & cloudy at 6pm · good to go" / "0% rain — no need to reschedule". */
export function weatherCard(w: WeatherReply): { summary: string; detail: string; condition: WeatherCondition } {
  const words = w.condition.replace('-', ' ');
  const advice = w.rainChance >= RAIN_LIKELY_PERCENT ? 'you could move it to another day' : 'no need to reschedule';
  return {
    summary: `${w.tempC}° & ${words} at ${hourLabel(w.time)} · ${readiness(w)}`,
    detail: `${w.rainChance}% rain — ${advice}`,
    condition: w.condition,
  };
}
