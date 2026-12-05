import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { KeyboardAvoidingView, Text } from 'react-native';
import { BottomSheet } from '@/components/BottomSheet';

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
