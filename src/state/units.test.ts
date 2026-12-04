import {
  formatClock,
  formatDistance,
  formatPace,
  formatShoeDistance,
  formatShortDistance,
  formatShortUnits,
  shortDistanceInUnits,
} from '@/state/units';

describe('units formatter', () => {
  it('writes distances and paces in km as today, and converted in miles', () => {
    const cases: [string, string, string][] = [
      [formatDistance(2.04, 'km'), '2.0 km', 'distance in km'],
      [formatDistance(2.04, 'mi'), '1.3 mi', 'distance in miles'],
      [formatPace(712, 'km'), '11:52 /km', 'pace per km'],
      [formatPace(712, 'mi'), '19:06 /mi', 'pace per mile'],
      [formatShoeDistance(500, 'km'), '500 km', 'shoe limit in km'],
      [formatShoeDistance(300, 'mi'), '186 mi', 'shoe slider low end in miles'],
      [formatShoeDistance(500, 'mi'), '311 mi', 'shoe limit in miles'],
      [formatShoeDistance(800, 'mi'), '497 mi', 'shoe slider high end in miles'],
      [formatShoeDistance(2000, 'km'), '2,000 km', 'shoe starting cap in km, with a thousands comma'],
      [formatShoeDistance(2000, 'mi'), '1,243 mi', 'shoe starting cap in miles'],
      [formatClock(1452), '24:12', 'clock under an hour'],
      [formatClock(3725), '1:02:05', 'clock from an hour'],
    ];
    for (const [actual, expected, label] of cases) {
      expect({ label, value: actual }).toEqual({ label, value: expected });
    }
  });
});

describe('short distances (the benchmark card)', () => {
  it('rounds once to whole metres, or yards with Miles, and writes the unit with a thousands comma', () => {
    const cases: [string, string, string][] = [
      [formatShortDistance(780, 'km'), '780 m', 'whole metres'],
      [formatShortDistance(780.4, 'km'), '780 m', 'rounds down under half a metre'],
      [formatShortDistance(780.6, 'km'), '781 m', 'rounds up from half a metre'],
      [formatShortDistance(999.5, 'km'), '1,000 m', 'rounds up into the thousands, with a comma'],
      [formatShortDistance(0, 'km'), '0 m', 'zero'],
      [formatShortDistance(780, 'mi'), '853 yd', '780 m in yards'],
      [formatShortDistance(0.9144, 'mi'), '1 yd', 'exactly one yard'],
      [formatShortDistance(1200, 'mi'), '1,312 yd', 'yards with a thousands comma'],
      [formatShortUnits(44, 'mi'), '44 yd', 'an already-rounded yard count'],
      [formatShortUnits(1200, 'km'), '1,200 m', 'an already-rounded metre count'],
    ];
    for (const [actual, expected, why] of cases) expect({ why, actual }).toEqual({ why, actual: expected });
    expect(shortDistanceInUnits(40, 'mi')).toBe(44);
    expect(shortDistanceInUnits(-20, 'km')).toBe(-20);
  });
});
