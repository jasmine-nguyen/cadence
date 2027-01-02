import {
  strengthChangeNote,
  strengthGoalNote,
  strengthGoalRefusalMessage,
  strengthRefusalMessage,
} from '@/features/plan/strengthDaysView';
import { SHARED_REFUSALS } from '@/features/refusalMessages';

describe('strengthChangeNote', () => {
  const none = {
    added: 0, removed: 0, weeksShort: 0, firstDay: '2026-12-09', lengthChanged: false, exercisesPending: false,
  };
  it.each([
    // [case, the reply's strengthChange, the note]
    ['days added say from when, and that exercises follow', { ...none, added: 2, exercisesPending: true },
      '2 strength days added from Wed 9 Dec. Exercises arrive in a few minutes.'],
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
    expect(strengthRefusalMessage({ code })).toMatch(explains);
  });

  it.each([
    // [the 409's code, the shared reason other screens show in the same words]
    ['plan_building', SHARED_REFUSALS.planBuilding.message],
    ['check_in_running', SHARED_REFUSALS.checkInRunning.message],
    ['pace_change_running', SHARED_REFUSALS.paceChangeRunning.message],
  ])('a %s refusal uses the same words as the other screens', (code, message) => {
    expect(strengthRefusalMessage({ code })).toBe(message);
  });

  it.each(['something_new', undefined])('an unknown refusal (%s) gets the general message', (code) => {
    expect(strengthRefusalMessage({ code })).toMatch(/can't be added right now/);
  });

  it('a usage limit says the day it lifts', () => {
    expect(strengthRefusalMessage({ code: 'coach_job_limit', limitDetails: { availableFrom: '2027-01-14' } })).toMatch(
      /14 Jan/,
    );
  });
});

describe('strengthGoalNote', () => {
  const tone = {
    strengthGoal: 'tone' as const, changed: true, firstDay: '2026-12-09', legDays: null,
    exercisesPending: false, exercisesNotStarted: false,
  };
  const same = { ...tone, changed: false, legDays: { added: 3, weeks: 5 } };
  it.each([
    // [case, the reply, the note]
    ['new workouts are on their way', { ...tone, exercisesPending: true },
      'Strength goal: Tone without bulk. Your workouts from Wed 9 Dec are being written for it and arrive in a few minutes.'],
    ['workouts she had for the goal are reused', tone,
      'Strength goal: Tone without bulk. Your workouts from Wed 9 Dec now follow it.'],
    ["the rewrite couldn't start", { ...tone, exercisesNotStarted: true },
      "Strength goal: Tone without bulk. Your workouts couldn't be rewritten just now and keep their exercises for now."],
    ['the same goal again', { ...tone, changed: false }, 'No change.'],
    ['a new goal with leg days', { ...tone, legDays: { added: 3, weeks: 5 } },
      'Strength goal: Tone without bulk. Your workouts from Wed 9 Dec now follow it. 3 of 5 weeks got a light leg day.'],
    ['leg days only, copied', same, '3 of 5 weeks got a light leg day.'],
    ['leg days only, being written', { ...same, exercisesPending: true },
      '3 of 5 weeks got a light leg day. Exercises arrive in a few minutes.'],
    ["leg days only, whose writing couldn't start", { ...same, exercisesNotStarted: true },
      "3 of 5 weeks got a light leg day. Exercises couldn't be written just now. Tap Add a weekly leg day in Strength goal to try again."],
    ['no leg day to add, but missing exercises are written', { ...same, legDays: { added: 0, weeks: 0 }, exercisesPending: true },
      'No upcoming week needs a leg day added. Exercises arrive in a few minutes.'],
    ["a new goal with leg days, whose writing couldn't start", { ...tone, legDays: { added: 3, weeks: 5 }, exercisesNotStarted: true },
      "Strength goal: Tone without bulk. Your workouts couldn't be rewritten just now and keep their exercises for now. 3 of 5 weeks got a light leg day. New leg days may be empty. Tap Add a weekly leg day in Strength goal to try again."],
    ['no week with room', { ...same, legDays: { added: 0, weeks: 5 } },
      "Your runs don't leave room for a leg day in the coming weeks."],
    ['every week already has one', { ...same, legDays: { added: 0, weeks: 0 } }, 'No upcoming week needs a leg day added.'],
  ])('%s', (_case, reply, note) => {
    expect(strengthGoalNote(reply)).toBe(note);
  });
});

describe('strengthGoalRefusalMessage', () => {
  it.each([
    // [the 409's code, what the message says]
    ['no_active_plan', 'Resume your plan first, then change your strength goal.'],
    ['plan_building', SHARED_REFUSALS.planBuilding.message],
    ['something_new', "Your strength goal can't be changed right now."],
  ])('a %s refusal says why in plain words', (code, message) => {
    expect(strengthGoalRefusalMessage({ code })).toBe(message);
  });
});
