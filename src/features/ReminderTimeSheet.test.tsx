import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { ReminderTimeSheet } from '@/features/ReminderTimeSheet';
import { settingsPatch } from '@/state/settings';

// lucide ships ESM Jest doesn't transform; the icons don't matter here.
jest.mock('@/components/icons', () => new Proxy({}, { get: () => () => null }));
jest.mock('react-native-safe-area-context', () => ({
  useSafeAreaInsets: () => ({ top: 0, bottom: 0, left: 0, right: 0 }),
}));

function renderSheet(selected: string) {
  const onPick = jest.fn();
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <ReminderTimeSheet visible selected={selected} onDismiss={() => {}} onPick={onPick} />,
    );
  });
  // One Pressable per time: the composite node carries onPress and the selected state.
  const rows = tree.root.findAll(
    (n) =>
      n.props.accessibilityRole === 'button' &&
      typeof n.props.onPress === 'function' &&
      n.props.accessibilityState?.selected !== undefined,
    { deep: false },
  );
  const label = (row: TestRenderer.ReactTestInstance): string =>
    row.findAll((n) => (n.type as unknown) === 'Text').map((n) => [n.props.children].flat().join(''))[0];
  return { rows, label, onPick };
}

// [A1] The sheet lists 5:00 AM to 9:45 PM in 15-minute steps, and every one saves as a time the server accepts.
test('the sheet offers every 15-minute time from 5:00 AM to 9:45 PM, each saving as a server time on the grid', () => {
  const { rows, label } = renderSheet('6:00 PM');
  const shown = rows.map(label);

  expect(shown).toHaveLength(68);
  expect(shown[0]).toBe('5:00 AM');
  expect(shown[shown.length - 1]).toBe('9:45 PM');
  expect(new Set(shown).size).toBe(shown.length);

  const saved = shown.map((t) => settingsPatch({ reminderTime: t }, '6:00 PM').reminderTime);
  // The same check the server's PATCH /me makes, plus the 15-minute grid, in order.
  saved.forEach((hhmm, i) => {
    expect(hhmm).toMatch(/^([01][0-9]|2[0-3]):[0-5][0-9]$/);
    const [h, m] = (hhmm as string).split(':').map(Number);
    expect(h * 60 + m).toBe(5 * 60 + i * 15);
  });
});

// [A2] The current time is marked, and tapping a time hands it back to be saved.
test('the time shown in Settings is marked selected, and tapping another picks it', () => {
  const { rows, label, onPick } = renderSheet('7:15 AM');

  const selected = rows.filter((r) => r.props.accessibilityState?.selected).map(label);
  expect(selected).toEqual(['7:15 AM']);

  const target = rows.find((r) => label(r) === '8:30 PM')!;
  act(() => target.props.onPress());
  expect(onPick).toHaveBeenCalledWith('8:30 PM');
});
