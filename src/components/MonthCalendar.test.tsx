import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { MonthCalendar } from '@/components';
import { isoDaysBetween } from '@/state/dates';
import { pressableLabelled, textIn } from '@/test-support/rendered';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);

const EVERY_DAY = isoDaysBetween('2026-12-26', '2027-01-20');

function renderCalendar(value = '2026-12-26') {
  const onPick = jest.fn();
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <MonthCalendar choices={EVERY_DAY} value={value} onPick={onPick} />,
    );
  });
  const buttons = () =>
    tree.root.findAll((n) => n.props.accessibilityRole === 'button' && 'disabled' in n.props, { deep: false });
  const button = (label: string) => pressableLabelled(tree.root, label);
  const days = () => buttons().filter((n) => !n.props.accessibilityLabel.endsWith('month'));
  const press = (label: string) => act(() => button(label).props.onPress());
  return { tree, button, days, press, onPick };
}

test('only the days in range can be picked, and a tap picks that day', () => {
  const { days, press, button, onPick } = renderCalendar();
  expect(days()).toHaveLength(31);
  const open = days().filter((d) => !d.props.disabled).map((d) => d.props.accessibilityLabel);
  expect(open).toEqual(['Sat 26 Dec', 'Sun 27 Dec', 'Mon 28 Dec', 'Tue 29 Dec', 'Wed 30 Dec', 'Thu 31 Dec']);
  expect(button('Sat 26 Dec').props.accessibilityState.selected).toBe(true);

  press('Mon 28 Dec');
  expect(onPick).toHaveBeenCalledWith('2026-12-28');
});

test('the arrows move between the months in range and stop at each end', () => {
  const { tree, button, days, press } = renderCalendar();
  expect(textIn(tree.root)).toContain('December 2026');
  expect(button('Previous month').props.disabled).toBe(true);

  press('Next month');
  expect(textIn(tree.root)).toContain('January 2027');
  expect(button('Next month').props.disabled).toBe(true);
  expect(days().filter((d) => !d.props.disabled)).toHaveLength(20);

  press('Previous month');
  expect(textIn(tree.root)).toContain('December 2026');
});

test('it opens on the picked day\'s month', () => {
  expect(textIn(renderCalendar('2027-01-04').tree.root)).toContain('January 2027');
});
