import { easyNote, readinessLabel, volumeBars, volumeDelta } from '@/state/insights';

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

describe('easy effort and recovery text', () => {
  it('praises a mostly easy week from 80% and asks to ease off below it', () => {
    expect(easyNote(80)).toEqual({ label: 'Kept easy — nice', tone: 'good' });
    expect(easyNote(100)).toEqual({ label: 'Kept easy — nice', tone: 'good' });
    expect(easyNote(79)).toEqual({ label: 'A bit hard — ease off', tone: 'caution' });
  });

  it('labels readiness, with a muted pill when there is no recent watch data', () => {
    expect(readinessLabel('good_to_go')).toEqual({ label: 'Good to go', tone: 'good' });
    expect(readinessLabel('take_it_easy')).toEqual({ label: 'Take it easy', tone: 'caution' });
    expect(readinessLabel(null)).toEqual({ label: 'No recent data', tone: 'muted' });
  });
});
