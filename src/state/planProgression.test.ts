import { planPaceLine, RUN_CAP_CHOICES, runCapChoice, runCapFromChoice } from '@/state/planProgression';

// Every cap she can pick is sent as its minutes (No limit as null) and shows as picked again from the saved value.
test.each(RUN_CAP_CHOICES.map((c) => [c.label, c.value]))('the %s cap round-trips', (_label, value) => {
  expect(runCapChoice(runCapFromChoice(value))).toBe(value);
});

test.each([
  ['No limit', null],
  ['45', 45],
])('the %s choice sends %p', (label, minutes) => {
  const choice = RUN_CAP_CHOICES.find((c) => c.label === label)!;
  expect(runCapFromChoice(choice.value)).toBe(minutes);
});

// The Plan screen names the cap only when the plan has one.
test.each([
  ['habit', 45, 'Build the routine · runs up to 45 min'],
  ['balanced', null, 'Balanced'],
] as const)('a %s plan capped at %p reads %p', (progression, cap, line) => {
  expect(planPaceLine(progression, cap)).toBe(line);
});
