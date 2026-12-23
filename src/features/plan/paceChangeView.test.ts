import { paceChangeNote, paceRefusalMessage } from '@/features/plan/paceChangeView';
import { SHARED_REFUSALS } from '@/features/refusalMessages';

describe('paceChangeNote', () => {
  const done = {
    id: 'p1',
    status: 'done' as const,
    progression: 'habit' as const,
    maxRunMin: 45,
    fromDate: '2026-12-14',
    before: { weekRunMin: 90 },
    after: { weekRunMin: 80 },
    goalShiftDays: 0,
  };

  it.each([
    // [case, the GET /plan/pace reply, what the note must say, what it must not]
    ['a finished change names the new pace and cap, from when, and that strength days stay', done,
      ['Go gently · runs up to 45 min', 'Mon 14 Dec', /strength days stay/i], [/goal date/i]],
    ['a change that moved the goal date says the new date',
      { ...done, progression: 'balanced' as const, maxRunMin: null, goalShiftDays: 14, newTargetDate: '2027-03-14' },
      ['Balanced', /goal date moved to Sun 14 Mar/i], [/runs up to/i]],
    ['a failed change says nothing was changed',
      { id: 'p1', status: 'failed' as const, progression: 'habit' as const, maxRunMin: null },
      [/nothing (was )?(changed|saved)/i], [/Go gently/]],
  ])('%s', (_case, reply, says, doesNotSay) => {
    const note = paceChangeNote(reply);
    for (const part of says) expect(note).toMatch(part);
    for (const part of doesNotSay) expect(note).not.toMatch(part);
  });
});

describe('paceRefusalMessage', () => {
  it.each([
    // [the 409's code, the shared reason other screens show in the same words]
    ['plan_building', SHARED_REFUSALS.planBuilding.message],
    ['check_in_running', SHARED_REFUSALS.checkInRunning.message],
    ['adjusted_tonight', SHARED_REFUSALS.adjustedTonight.message],
    ['pace_change_running', SHARED_REFUSALS.paceChangeRunning.message],
  ])('a %s refusal uses the same words as the other screens', (code, message) => {
    expect(message).toEqual(expect.any(String));
    expect(paceRefusalMessage(code)).toBe(message);
  });

  it.each([
    // [the 409's code, what the message explains]
    ['no_active_plan', /resume your plan/i],
    ['something_new', /can't be changed right now/i],
    [undefined, /can't be changed right now/i],
  ])('a %s refusal explains why in plain words', (code, explains) => {
    expect(paceRefusalMessage(code)).toMatch(explains);
  });

  it('a usage limit says the day it lifts', () => {
    expect(paceRefusalMessage('monthly_limit', { availableFrom: '2027-02-01' })).toBe(
      'Cadence has reached its limit for this month. Try again from 1 Feb.',
    );
  });
});
