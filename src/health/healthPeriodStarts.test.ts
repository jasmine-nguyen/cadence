import { healthPeriodStarts } from '@/health/healthPeriodStarts';
import type { MenstrualFlowSample } from '@/health/periodHealth';

// Health stores one menstrual-flow entry per day, not a list of periods. Starts are sent only on or after
// EARLIEST (today − 365); the app reads 45 days further back so a period crossing that edge keeps its real first day.
const EARLIEST = '2026-01-01';

const flow = (day: string, cycleStart = false, level: MenstrualFlowSample['flow'] = 'medium'): MenstrualFlowSample => ({
  day,
  flow: level,
  cycleStart,
});

test.each<[string, MenstrualFlowSample[], string[]]>([
  [
    'a day marked as the cycle start is a start; the flow days after it are not',
    [flow('2026-11-02', true), flow('2026-11-03'), flow('2026-11-04', false, 'light')],
    ['2026-11-02'],
  ],
  [
    'an unmarked run of flow days starts on its first day, whatever order Health returns them in',
    [flow('2026-10-07'), flow('2026-10-05', false, 'heavy'), flow('2026-10-06')],
    ['2026-10-05'],
  ],
  [
    'a "none" entry is no flow, so it never starts a period',
    [flow('2026-09-01', false, 'none'), flow('2026-09-03', false, 'unspecified'), flow('2026-09-04')],
    ['2026-09-03'],
  ],
  [
    'spotting a few days before a marked start is the same period: only the marked day is kept',
    [flow('2026-08-03', false, 'light'), flow('2026-08-06', true), flow('2026-08-07')],
    ['2026-08-06'],
  ],
  [
    'two marked starts a week apart are one period, kept as the earlier',
    [flow('2026-07-01', true), flow('2026-07-08', true)],
    ['2026-07-01'],
  ],
  [
    'separate periods come back newest first, each once, with several entries on a day counted once',
    [flow('2026-05-10', true), flow('2026-05-10'), flow('2026-06-07'), flow('2026-06-08'), flow('2026-07-05', true)],
    ['2026-07-05', '2026-06-07', '2026-05-10'],
  ],
  [
    'a period that began before the window is never sent as a fake start at its edge',
    [flow('2025-12-30', true), flow('2025-12-31'), flow('2026-01-01'), flow('2026-01-02'), flow('2026-01-28', true)],
    ['2026-01-28'],
  ],
  [
    'an unmarked period that began before the window is dropped too',
    [flow('2025-12-31'), flow('2026-01-01'), flow('2026-01-02')],
    [],
  ],
  // [A4] the 7-day rule's edge: 8 days apart are two periods, marked or not
  [
    'two marked starts 8 days apart are two periods',
    [flow('2026-07-01', true), flow('2026-07-09', true)],
    ['2026-07-09', '2026-07-01'],
  ],
  [
    'unmarked flow days 8 days apart are two periods',
    [flow('2026-10-01'), flow('2026-10-09')],
    ['2026-10-09', '2026-10-01'],
  ],
  // [A5] a start on the window's first day is inside the year the server takes
  ["a start on the window's first day is sent", [flow(EARLIEST, true)], [EARLIEST]],
  ['no flow entries: no starts', [], []],
])('%s', (_case, samples, starts) => {
  expect(healthPeriodStarts(samples, EARLIEST)).toEqual(starts);
});
