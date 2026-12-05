import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { KeyboardAvoidingView, Modal, Text } from 'react-native';
import { BottomSheet, SheetFrame } from '@/components/BottomSheet';

jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);

// A sheet with text fields (Shoes) must lift above the keyboard rather than sit under it.
test('an open sheet draws its contents inside a keyboard-avoiding view', () => {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <BottomSheet visible onDismiss={() => {}}>
        <Text testID="sheet-field">Already run</Text>
      </BottomSheet>,
    );
  });
  const lifts = tree.root.findAllByType(KeyboardAvoidingView);
  expect(lifts.some((lift) => lift.findAll((n) => n.props.testID === 'sheet-field').length > 0)).toBe(true);
});

// How did it feel is already a transparent-modal route: its sheet must not open a second Modal,
// and a tap outside the sheet still closes it.
test('the sheet frame opens no Modal of its own and a backdrop tap dismisses it', () => {
  const onDismiss = jest.fn();
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <SheetFrame onDismiss={onDismiss}>
        <Text>How did it feel?</Text>
      </SheetFrame>,
    );
  });
  expect(tree.root.findAllByType(Modal)).toHaveLength(0);
  const backdrop = tree.root.find(
    (n) => n.props.accessibilityLabel === 'Dismiss' && typeof n.props.onPress === 'function',
  );
  act(() => backdrop.props.onPress());
  expect(onDismiss).toHaveBeenCalledTimes(1);
});
