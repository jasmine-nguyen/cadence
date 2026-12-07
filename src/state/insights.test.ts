import { benchmarkCard, consistencyCard, easyLockedNote, easyNote, readinessLabel, shoeCard, volumeBars, volumeDelta } from '@/state/insights';

describe('shoe card', () => {
  it('never nudges or breaks the bar when no limit above 0 is saved', () => {
    expect(shoeCard(82, 0, 'km')).toEqual({ pct: 0, tone: 'good', label: '82 km / 0 km · plenty of life left' });
  });

  it('stays green below 85% of her limit, turns gold from 85%, says replace at the limit and caps the bar', () => {
    const cases: [number, number, 'km' | 'mi', number, string, string][] = [
      [82, 500, 'km', 0.164, 'good', '82 km / 500 km · plenty of life left'],
      [424, 500, 'km', 0.848, 'good', '424 km / 500 km · plenty of life left'],
      [425, 500, 'km', 0.85, 'caution', '425 km / 500 km · time to replace soon'],
      [500, 500, 'km', 1, 'caution', '500 km / 500 km · time to replace'],
      [520, 500, 'km', 1, 'caution', '520 km / 500 km · time to replace'],
      [82, 500, 'mi', 0.164, 'good', '51 mi / 311 mi · plenty of life left'],
    ];
    for (const [km, thresholdKm, units, pct, tone, label] of cases) {
      const view = shoeCard(km, thresholdKm, units);
      expect({ km, tone: view.tone, label: view.label }).toEqual({ km, tone, label });
      expect(view.pct).toBeCloseTo(pct, 3);
    }
  });
});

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

  it('picks the consistency card: locked, no runs this week, first run logged, or the full card', () => {
    const plan = { dataReady: true as const, done: 0, total: 4, streak: 0, doneInPlan: 0 };
    expect(consistencyCard({ dataReady: false })).toBe('locked');
    expect(consistencyCard({ ...plan, total: 0 })).toBe('none');
    expect(consistencyCard({ ...plan, done: 1, doneInPlan: 1 })).toBe('first');
    // Her only plan run was last week: nothing done this week, so not "first session logged".
    expect(consistencyCard({ ...plan, doneInPlan: 1 })).toBe('full');
    expect(consistencyCard({ ...plan, done: 2, doneInPlan: 5, streak: 3 })).toBe('full');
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

  // Without her heart-rate values the share never fills, so it mustn't wait for a run; an older server sends no reason.
  it('says why easy effort has no share: no heart-rate values, else no easy runs yet', () => {
    expect(easyLockedNote({ dataReady: false, reason: 'no_heart_rate' })).toBe(
      'Needs your heart-rate values to show easy effort',
    );
    expect(easyLockedNote({ dataReady: false, reason: 'no_runs' })).toBe('No easy runs yet this week');
    expect(easyLockedNote({ dataReady: false })).toBe('No easy runs yet this week');
  });

  it('labels readiness, with a muted pill when there is no recent watch data', () => {
    expect(readinessLabel('good_to_go')).toEqual({ label: 'Good to go', tone: 'good' });
    expect(readinessLabel('take_it_easy')).toEqual({ label: 'Take it easy', tone: 'caution' });
    expect(readinessLabel(null)).toEqual({ label: 'No recent data', tone: 'muted' });
  });
});

describe('benchmark card', () => {
  it('shows her latest result in metres or yards, and the change from her second result on', () => {
    const cases: [number, number | null, 'km' | 'mi', string, string, string][] = [
      [780, null, 'km', '780 m', 'first result', 'none'],
      [780, 740, 'km', '780 m', '+40 m', 'up'],
      [760, 780, 'km', '760 m', '−20 m', 'down'],
      [780, 780, 'km', '780 m', 'same as last time', 'none'],
      [1200, 1100, 'km', '1,200 m', '+100 m', 'up'],
      [780, null, 'mi', '853 yd', 'first result', 'none'],
      [780, 740, 'mi', '853 yd', '+44 yd', 'up'],
      [760, 780, 'mi', '831 yd', '−22 yd', 'down'],
      [781, 780, 'mi', '854 yd', '+1 yd', 'up'],
    ];
    for (const [metres, previousMetres, units, value, delta, direction] of cases) {
      const card = benchmarkCard({ dataReady: true, metres, previousMetres }, units);
      expect({ metres, previousMetres, units, ...card }).toEqual({ metres, previousMetres, units, value, delta, direction });
    }
  });
});
