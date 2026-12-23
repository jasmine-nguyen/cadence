import { holdWeekNote, holdWeekRefusalMessage } from '@/features/plan/holdWeekView';
import { SHARED_REFUSALS } from '@/features/refusalMessages';

describe('holdWeekNote', () => {
  const held = { shortened: 3, weekStart: '2026-12-14', alreadyHeld: false };
  it.each([
    // [case, the reply, the note]
    ['runs shortened, watch tonight', { holdWeek: held, watchUpdate: 'tonight' as const },
      'Next week is a hold week: 3 runs shortened. Your watch catches up tonight.'],
    ['one run shortened from 22:00', { holdWeek: { ...held, shortened: 1 }, watchUpdate: 'tomorrow_night' as const },
      'Next week is a hold week: 1 run shortened. Your watch catches up tomorrow night.'],
    ['already at this week\'s level', { holdWeek: { ...held, shortened: 0, alreadyHeld: true }, watchUpdate: 'tonight' as const },
      "Next week is already at this week's level. No change."],
  ])('%s', (_case, reply, note) => {
    expect(holdWeekNote(reply)).toBe(note);
  });
});

describe('holdWeekRefusalMessage', () => {
  it.each([
    // [the 409's code, what the message explains]
    ['no_active_plan', /resume your plan/i],
    ['last_week', /last week/i],
    ['not_started', /hasn't started/i],
    ['cant_hold', /can't be shortened/i],
  ])('a %s refusal explains why in plain words', (code, explains) => {
    expect(holdWeekRefusalMessage({ code })).toMatch(explains);
  });

  it.each([
    // [the 409's code, the shared reason other screens show in the same words]
    ['plan_building', SHARED_REFUSALS.planBuilding.message],
    ['check_in_running', SHARED_REFUSALS.checkInRunning.message],
    ['plan_changed', SHARED_REFUSALS.planChanged.message],
  ])('a %s refusal uses the same words as the other screens', (code, message) => {
    expect(holdWeekRefusalMessage({ code })).toBe(message);
  });

  it.each(['something_new', undefined])('an unknown refusal (%s) gets the general message', (code) => {
    expect(holdWeekRefusalMessage({ code })).toMatch(/can't be held right now/);
  });
});
