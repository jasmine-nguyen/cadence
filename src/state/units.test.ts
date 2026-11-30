import { formatClock, formatDistance, formatPace, formatShoeDistance } from '@/state/units';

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
      [formatClock(1452), '24:12', 'clock under an hour'],
      [formatClock(3725), '1:02:05', 'clock from an hour'],
      // the mile conversion is exact, not 1.6 (which would read 6.3)
      [formatDistance(10, 'mi'), '6.2 mi', '10 km in miles'],
    ];
    for (const [actual, expected, label] of cases) {
      expect({ label, value: actual }).toEqual({ label, value: expected });
    }
  });
});
