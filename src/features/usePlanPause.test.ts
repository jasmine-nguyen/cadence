import { resumedMessage } from '@/features/usePlanPause';

// After a resume she sees the day her runs start again; from 10pm the server starts them a day later.
test.each([
  ['before 10pm: runs start tomorrow', '2026-12-01', '2026-11-30', 'Your runs start again on Tue 1 Dec.'],
  [
    'after 10pm: runs start the day after tomorrow, with the note',
    '2026-12-03',
    '2026-12-01',
    "Your runs start again on Thu 3 Dec. Tonight's 10pm watch update has already run, so they start a day later.",
  ],
])('resumedMessage %s', (_when, resumedFrom, today, expected) => {
  expect(resumedMessage(resumedFrom, today)).toBe(expected);
});
