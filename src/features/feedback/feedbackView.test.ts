import type { FeedbackReply } from '@/api/server';
import { hurtsCopy, nextUpLabel, savedCopy } from '@/features/feedback/feedbackView';

type NextUp = FeedbackReply['nextUp'];

/** Fri 27 Nov 2026. */
const friday: NextUp = { date: '2026-11-27', title: 'Easy run', minutes: 30 };

describe('saved screen after How did it feel?', () => {
  it('says what the coach will do for each rating, naming the next run day when there is one', () => {
    const cases: [FeedbackReply['effortRating'], NextUp, string][] = [
      ['moderate', friday, 'Your coach will keep Friday at a similar effort.'],
      ['hard', friday, 'Your coach will take that into account at the next plan check.'],
      ['max_effort', friday, 'Your coach will take that into account at the next plan check.'],
      ['light', friday, 'Your coach will see this at the next plan check.'],
      ['very_light', friday, 'Your coach will see this at the next plan check.'],
      ['hard', null, 'Your coach will take that into account at the next plan check.'],
      ['light', null, 'Your coach will see this at the next plan check.'],
    ];
    for (const [rating, nextUp, line] of cases) {
      expect(savedCopy(rating, nextUp)).toBe(line);
    }
    // With no next run, Moderate names no day either.
    const noNextRun = savedCopy('moderate', null);
    expect(noNextRun).toMatch(/at the next plan check\.$/);
    expect(noNextRun).not.toMatch(/day/);
  });

  it('after "Something hurts" says what the plan check will do, only when there is a run to ease', () => {
    expect(hurtsCopy(friday)).toMatch(/ease your hard and long runs for 3 days.*skip your run.*doctor or physio/);
    expect(hurtsCopy(null)).not.toMatch(/plan check/);
    expect(hurtsCopy(null)).toMatch(/doctor or physio/);
  });

  it('labels the next run with its weekday, title and planned minutes', () => {
    expect(nextUpLabel(friday)).toEqual({ heading: 'Next up · Friday', detail: 'Easy run · ~30 min' });
    expect(nextUpLabel({ date: '2026-11-30', title: 'Long run', minutes: null })).toEqual({
      heading: 'Next up · Monday',
      detail: 'Long run',
    });
  });
});
