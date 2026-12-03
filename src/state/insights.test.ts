import { volumeBars, volumeDelta } from '@/state/insights';

describe('insights text', () => {
  it('says how this week compares with last week, with a neutral arrow when either week has no runs', () => {
    const cases: [number, number | null, string, string][] = [
      [5, 38, '+38% vs last wk', 'up'],
      [5, -12, '−12% vs last wk', 'down'],
      [5, 0, 'same as last wk', 'none'],
      [5, null, 'none last wk', 'none'],
      [0, null, 'No runs yet this week', 'none'],
    ];
    for (const [km, deltaPct, label, direction] of cases) {
      expect({ km, deltaPct, ...volumeDelta(km, deltaPct) }).toEqual({ km, deltaPct, label, direction });
    }
  });

  it('scales the weekly bars to the biggest week, and keeps them flat with no runs', () => {
    expect(volumeBars([5, 10, 7.5])).toEqual([0.5, 1, 0.75]);
    expect(volumeBars([0, 0, 0])).toEqual([0, 0, 0]);
  });
});
