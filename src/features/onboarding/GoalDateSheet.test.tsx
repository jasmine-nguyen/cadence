import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Chip } from '@/components';
import { GoalDateSheet } from '@/features/onboarding/GoalDateSheet';
import { pressableLabelled, textIn } from '@/test-support/rendered';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);

function renderSheet(value: string | undefined) {
  const onPick = jest.fn();
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <GoalDateSheet
        visible
        onDismiss={() => {}}
        startDate="2026-12-28"
        latestTargetDate="2027-06-27"
        value={value}
        onPick={onPick}
      />,
    );
  });
  return { root: tree.root, noDate: tree.root.findByType(Chip), onPick };
}

test('with no date it opens on the first Sunday’s month, and only Sundays can be picked', () => {
  const { root, noDate, onPick } = renderSheet(undefined);
  expect(textIn(root)).toContain('January 2027');
  expect(noDate.props.selected).toBe(true);
  expect(pressableLabelled(root, 'Sat 9 Jan').props.disabled).toBe(true);

  const sunday = pressableLabelled(root, 'Sun 10 Jan');
  expect(sunday.props.disabled).toBe(false);
  act(() => sunday.props.onPress());
  expect(onPick).toHaveBeenCalledWith('2027-01-10');
});

test('with a date it opens on that month, and No date clears it', () => {
  const { root, noDate, onPick } = renderSheet('2027-03-28');
  expect(textIn(root)).toContain('March 2027');
  expect(noDate.props.selected).toBe(false);
  act(() => noDate.props.onPress());
  expect(onPick).toHaveBeenCalledWith(undefined);
});
