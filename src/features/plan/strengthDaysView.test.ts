import { strengthChangeNote, strengthRefusalMessage } from '@/features/plan/strengthDaysView';

describe('strengthChangeNote', () => {
  const none = { added: 0, removed: 0, weeksShort: 0, firstDay: '2026-12-09', exercisesPending: false };
  it.each([
    // [case, the reply's strengthChange, the note]
    ['days added say from when, and that exercises follow', { ...none, added: 2, exercisesPending: true },
      '2 strength days added from Wed 9 Dec. Exercises arrive in a few minutes.'],
    ['one day removed', { ...none, removed: 1 }, '1 strength day removed.'],
    ['nothing changed', none, 'No change.'],
    ['a week with no free day says so', { ...none, added: 1, weeksShort: 2, exercisesPending: true },
      '1 strength day added from Wed 9 Dec. Exercises arrive in a few minutes. Some weeks had no free day for every strength day.'],
  ])('%s', (_case, change, note) => {
    expect(strengthChangeNote(change)).toBe(note);
  });
});

describe('strengthRefusalMessage', () => {
  it.each([
    // [the 409's code, what the message explains]
    ['plan_building', /still being built/],
    ['check_in_running', /coach is still adjusting/i],
    ['no_active_plan', /resume your plan/i],
    ['plan_changed', /changed/i],
  ])('a %s refusal explains why in plain words', (code, explains) => {
    expect(strengthRefusalMessage(code)).toMatch(explains);
  });

  it('never shows the raw code', () => {
    for (const code of ['plan_building', 'check_in_running', 'no_active_plan', 'plan_changed', 'something_new']) {
      const message = strengthRefusalMessage(code);
      expect(message.length).toBeGreaterThan(0);
      expect(message).not.toContain('_');
    }
  });
});
