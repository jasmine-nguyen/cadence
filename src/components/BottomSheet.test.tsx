import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { KeyboardAvoidingView, Modal, Text } from 'react-native';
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

// How did it feel closes in two steps: a tap outside asks to close, and the route is left only
// once the sheet has slid away (onClosed), so the panel never vanishes mid-screen.
test('a backdrop tap asks to close, and onClosed fires once the closing sheet has slid away', () => {
  jest.useFakeTimers();
  try {
    const onDismiss = jest.fn();
    const onClosed = jest.fn();
    const sheet = (visible: boolean) => (
      <BottomSheet visible={visible} onDismiss={onDismiss} onClosed={onClosed}>
        <Text>How did it feel?</Text>
      </BottomSheet>
    );
    let tree!: TestRenderer.ReactTestRenderer;
    act(() => {
      tree = TestRenderer.create(sheet(true));
    });
    act(() => {
      jest.advanceTimersByTime(1000);
    });
    const backdrop = tree.root.find(
      (n) => n.props.accessibilityLabel === 'Dismiss' && typeof n.props.onPress === 'function',
    );
    act(() => backdrop.props.onPress());
    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(onClosed).not.toHaveBeenCalled();

    act(() => tree.update(sheet(false)));
    act(() => {
      jest.advanceTimersByTime(1000);
    });
    expect(tree.root.findAllByType(Modal)).toHaveLength(0);
    expect(onClosed).toHaveBeenCalledTimes(1);
  } finally {
    jest.useRealTimers();
  }
});

// [A5] Reopened before it has slid away (a quick second tap), the sheet stays open and never reports closed.
test('a sheet reopened mid-slide stays open and never reports closed', () => {
  jest.useFakeTimers();
  try {
    const onClosed = jest.fn();
    const sheet = (visible: boolean) => (
      <BottomSheet visible={visible} onDismiss={() => {}} onClosed={onClosed}>
        <Text>Shoes</Text>
      </BottomSheet>
    );
    let tree!: TestRenderer.ReactTestRenderer;
    act(() => {
      tree = TestRenderer.create(sheet(true));
    });
    act(() => {
      jest.advanceTimersByTime(1000);
    });
    act(() => tree.update(sheet(false)));
    act(() => {
      jest.advanceTimersByTime(1);
    });
    act(() => tree.update(sheet(true)));
    act(() => {
      jest.advanceTimersByTime(1000);
    });
    expect(tree.root.findAllByType(Modal)).toHaveLength(1);
    expect(onClosed).not.toHaveBeenCalled();
  } finally {
    jest.useRealTimers();
  }
});
