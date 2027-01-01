import { chartBars, gainLine, historyBars, needsLine, noGainLine, strengthHeadline } from '@/state/strengthProgress';

describe('strength progress text', () => {
  it('writes a gain as a weight rise, a reps rise at the same weight, or a bodyweight reps rise, in kg', () => {
    const cases: [number, number, number, number, number, string][] = [
      [4, 10, 6, 10, 8, 'Seated row: 4 → 6 kg in 8 weeks'],
      [4, 10, 4, 14, 6, 'Seated row: 10 → 14 reps at 4 kg in 6 weeks'],
      [0, 10, 0, 14, 3, 'Seated row: 10 → 14 reps in 3 weeks'],
      [4, 10, 6, 8, 1, 'Seated row: 4 → 6 kg in 1 week'],
    ];
    for (const [fromKg, fromReps, toKg, toReps, weeks, line] of cases) {
      const gain = {
        exerciseId: 202,
        title: 'Seated row',
        from: { weightKg: fromKg, reps: fromReps },
        to: { weightKg: toKg, reps: toReps },
        weeks,
      };
      expect(gainLine(gain)).toBe(line);
    }
  });

  it('says how many more sessions a gain needs, and stays neutral once there is enough but no gain', () => {
    expect(needsLine(2)).toBe('Progress shows after 2 more sessions of the same exercise');
    expect(needsLine(1)).toBe('Progress shows after 1 more session of the same exercise');
    expect(noGainLine()).toBe('Keep going: gains show as your weights or reps go up');
  });

  it('heads the card with this week’s sessions and kg lifted', () => {
    // [A6] none yet reads neutral; a day marked done by hand (no saved kg) never says "0 kg lifted".
    const cases: [number, number, string][] = [
      [2, 1240, '2 sessions this week · 1,240 kg lifted'],
      [1, 0, '1 session this week'],
      [0, 0, 'No strength sessions yet this week'],
    ];
    for (const [sessionsThisWeek, volumeKgThisWeek, line] of cases) {
      expect(strengthHeadline({ sessionsThisWeek, volumeKgThisWeek })).toBe(line);
    }
  });

  it('sizes each bar against the biggest period and captions it with its sessions, never "0 sessions"', () => {
    const weeks = [
      { start: '2026-11-16', volumeKg: 0, sessions: 0 },
      { start: '2026-11-23', volumeKg: 500, sessions: 1 },
      { start: '2026-11-30', volumeKg: 1000, sessions: 2 },
    ];
    const bars = chartBars(weeks, 'weeks');
    expect(bars.map((bar) => bar.height)).toEqual([0, 0.5, 1]);
    expect(bars.map((bar) => bar.caption)).toEqual(['—', '1 session', '2 sessions']);

    const empty = chartBars([{ month: '2026-12', volumeKg: 0, sessions: 0 }], 'months');
    expect(empty.map((bar) => bar.height)).toEqual([0]);
  });

  it("charts an exercise's latest 8 sessions by weight, or by reps when it's bodyweight", () => {
    const weighted = Array.from({ length: 9 }, (_, i) => ({ date: `2026-11-${10 + i}`, weightKg: i + 1, reps: 10 }));
    const bars = historyBars(weighted);
    expect(bars.map((bar) => bar.height)).toEqual([2, 3, 4, 5, 6, 7, 8, 9].map((kg) => kg / 9));
    expect([bars[0].label, bars[0].caption, bars[7].caption]).toEqual(['11 Nov', '2 kg × 10', '9 kg × 10']);

    const plank = historyBars([{ date: '2026-11-02', weightKg: 0, reps: 10 }, { date: '2026-11-09', weightKg: 0, reps: 1 }]);
    expect(plank.map((bar) => [bar.height, bar.caption])).toEqual([[1, '10 reps'], [0.1, '1 rep']]);
  });
});
