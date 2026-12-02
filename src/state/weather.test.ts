import type { WeatherReply } from '@/api/server';
import { Cloud, CloudLightning, CloudRain, CloudSnow, CloudSun, Sun } from '@/components/icons';
import { conditionIcon, weatherCard, weatherChip } from '@/state/weather';

const forecast = (overrides: Partial<WeatherReply> = {}): WeatherReply => ({
  date: '2026-11-25',
  time: '18:00',
  tempC: 13,
  rainChance: 0,
  condition: 'cloudy',
  ...overrides,
});

const DRY = '0% rain — no need to reschedule';

describe('the forecast for her run reads as Today’s chip and Workout Detail’s card', () => {
  it('shows the temperature on Today’s chip', () => {
    expect(weatherChip(forecast())).toBe('13°');
  });

  it.each<[string, Partial<WeatherReply>, string, string]>([
    ['a dry evening is good to go', {}, '13° & cloudy at 6pm · good to go', DRY],
    ['a morning run on the half hour', { time: '06:30', condition: 'clear' }, '13° & clear at 6:30am · good to go', DRY],
    ['partly cloudy reads as two words', { condition: 'partly-cloudy' }, '13° & partly cloudy at 6pm · good to go', DRY],
    [
      'a 60% rain chance suggests moving it',
      { condition: 'rain', rainChance: 60 },
      '13° & rain at 6pm · rain likely',
      '60% rain — you could move it to another day',
    ],
    [
      'storms are called out first',
      { condition: 'storm', rainChance: 70, tempC: 31 },
      '31° & storm at 6pm · storms likely',
      '70% rain — you could move it to another day',
    ],
    ['a hot evening says take it easy', { tempC: 30, condition: 'clear' }, '30° & clear at 6pm · hot · take it easy', DRY],
    // [A11] Boundaries: 49% stays dry, 29° isn't hot, midnight and noon read as 12am / 12pm.
    ['a 49% rain chance on a cloudy evening is still good to go', { rainChance: 49 }, '13° & cloudy at 6pm · good to go', '49% rain — no need to reschedule'],
    // Rain or drizzle never reads "good to go", however low the chance.
    [
      'drizzle at a 49% chance is called out',
      { condition: 'drizzle', rainChance: 49 },
      '13° & drizzle at 6pm · drizzle possible',
      '49% rain — no need to reschedule',
    ],
    [
      'rain at a 0% chance is called out',
      { condition: 'rain' },
      '13° & rain at 6pm · rain possible',
      DRY,
    ],
    [
      'light rain is called out before heat',
      { condition: 'rain', rainChance: 20, tempC: 31 },
      '31° & rain at 6pm · rain possible',
      '20% rain — no need to reschedule',
    ],
    [
      'exactly 50% rain suggests moving it',
      { rainChance: 50 },
      '13° & cloudy at 6pm · rain likely',
      '50% rain — you could move it to another day',
    ],
    ['29° is not hot', { tempC: 29 }, '29° & cloudy at 6pm · good to go', DRY],
    [
      'rain is called out before heat',
      { tempC: 32, rainChance: 80 },
      '32° & cloudy at 6pm · rain likely',
      '80% rain — you could move it to another day',
    ],
    ['a midnight run', { time: '00:00' }, '13° & cloudy at 12am · good to go', DRY],
    ['a noon run', { time: '12:00' }, '13° & cloudy at 12pm · good to go', DRY],
  ])('%s', (_case, overrides, summary, detail) => {
    expect(weatherCard(forecast(overrides))).toMatchObject({ summary, detail });
  });
});

it.each([
  ['clear', Sun],
  ['partly-cloudy', CloudSun],
  ['cloudy', Cloud],
  ['fog', Cloud],
  ['drizzle', CloudRain],
  ['rain', CloudRain],
  ['snow', CloudSnow],
  ['storm', CloudLightning],
] as const)('a %s forecast shows its own glyph', (condition, icon) => {
  expect(conditionIcon(condition)).toBe(icon);
});
