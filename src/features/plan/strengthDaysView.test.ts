import { strengthChangeNote, strengthRefusalMessage } from '@/features/plan/strengthDaysView';
import { SHARED_REFUSALS } from '@/features/refusalMessages';

describe('strengthChangeNote', () => {
  const none = {
    added: 0, removed: 0, weeksShort: 0, firstDay: '2026-12-09', lengthChanged: false, exercisesPending: false,
  };
  it.each([
    // [case, the reply's strengthChange, the note]
    ['days added say from when, and that exercises follow', { ...none, added: 2, exercisesPending: true },
      '2 strength days added from Wed 9 Dec. Exercises arrive in a few minutes.'],
    ['one day removed', { ...none, removed: 1 }, '1 strength day removed.'],
    ['nothing changed', none, 'No change.'],
    ['a week with no free day says so', { ...none, added: 1, weeksShort: 2, exercisesPending: true },
      '1 strength day added from Wed 9 Dec. Exercises arrive in a few minutes. Some weeks had no free day for every strength day.'],
    ['a new length says when its sessions start', { ...none, lengthChanged: true, exercisesPending: true },
      'Sessions are 20 min from Wed 9 Dec. Exercises arrive in a few minutes.'],
    ['a new length with nothing left to rewrite', { ...none, lengthChanged: true },
      'Sessions are 20 min from Wed 9 Dec.'],
  ])('%s', (_case, change, note) => {
    expect(strengthChangeNote(change, 20)).toBe(note);
  });
});

describe('strengthRefusalMessage', () => {
  it.each([
    // [the 409's code, what the message explains]
    ['no_active_plan', /resume your plan/i],
    ['plan_changed', /changed/i],
    ['gym_not_connected', /connect your gym monster/i],
  ])('a %s refusal explains why in plain words', (code, explains) => {
    expect(strengthRefusalMessage(code)).toMatch(explains);
  });

  it.each([
    // [the 409's code, the shared reason other screens show in the same words]
    ['plan_building', SHARED_REFUSALS.planBuilding.message],
    ['check_in_running', SHARED_REFUSALS.checkInRunning.message],
    ['pace_change_running', SHARED_REFUSALS.paceChangeRunning.message],
  ])('a %s refusal uses the same words as the other screens', (code, message) => {
    expect(strengthRefusalMessage(code)).toBe(message);
  });

  it.each(['something_new', undefined])('an unknown refusal (%s) gets the general message', (code) => {
    expect(strengthRefusalMessage(code)).toMatch(/can't be changed right now/);
  });

  it('a usage limit says the day it lifts', () => {
    expect(strengthRefusalMessage('coach_job_limit', { availableFrom: '2027-01-14', limit: 4, windowDays: 30 })).toBe(
      "You've asked your coach for 4 changes in the last 30 days. You can ask again from 14 Jan.",
    );
  });
});
