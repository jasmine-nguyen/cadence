import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Animated, KeyboardAvoidingView, Modal, StyleSheet, Text } from 'react-native';
import { BottomSheet } from '@/components/BottomSheet';
import { pressableLabelled } from '@/test-support/rendered';
import { panTouch } from '@/test-support/touches';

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
    const backdrop = pressableLabelled(tree.root, 'Dismiss');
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

describe('dragging the handle', () => {
  beforeEach(() => jest.useFakeTimers());
  afterEach(() => jest.useRealTimers());

  const settle = () => act(() => jest.advanceTimersByTime(1000));

  function openSheet() {
    const onDismiss = jest.fn();
    const sheet = (visible: boolean) => (
      <BottomSheet visible={visible} onDismiss={onDismiss}>
        <Text>Add a run</Text>
      </BottomSheet>
    );
    let tree!: TestRenderer.ReactTestRenderer;
    act(() => {
      tree = TestRenderer.create(sheet(true));
    });
    settle();
    const handle = () => tree.root.findAll((n) => n.props.testID === 'sheet-handle')[0].props;
    let now = 1000;
    return {
      onDismiss,
      hide: () => act(() => tree.update(sheet(false))),
      isMounted: () => tree.root.findAllByType(Modal).length > 0,
      panelY: () => {
        // The live value: a native-driven animation never re-renders its style.
        const styles = tree.root.findAll((n) => n.props.style).map((n) => StyleSheet.flatten(n.props.style));
        const slide = styles.map((s) => s?.transform?.[0]?.translateY).find((y) => y instanceof Animated.Value);
        return (slide as unknown as { __getValue(): number }).__getValue();
      },
      grab: () =>
        act(() => {
          handle().onResponderGrant(panTouch(200, 40, { at: (now += 10) }));
          // PanResponder times speed from the first move on.
          handle().onResponderMove(panTouch(200, 40, { at: (now += 10) }));
        }),
      dragBy: (dy: number, ms: number) =>
        act(() => handle().onResponderMove(panTouch(200, 40 + dy, { fromY: 40, at: (now += ms) }))),
      letGo: () => act(() => handle().onResponderRelease(panTouch(200, 40, { active: false, at: (now += 10) }))),
      takenAway: () => act(() => handle().onResponderTerminate(panTouch(200, 40, { active: false, at: (now += 10) }))),
    };
  }

  test.each([
    ['a long slow drag down closes', 81, 1000, 1],
    ['a short slow drag down stays open', 80, 1000, 0],
    ['a short flick down closes', 30, 40, 1],
    ['a flick up stays open', -100, 40, 0],
  ])('%s', (_, dy, ms, closes) => {
    const sheet = openSheet();
    sheet.grab();
    sheet.dragBy(dy, ms);
    sheet.letGo();
    expect(sheet.onDismiss).toHaveBeenCalledTimes(closes);
  });

  test('a touch taken away mid-drag closes nothing', () => {
    const sheet = openSheet();
    sheet.grab();
    sheet.dragBy(200, 1000);
    sheet.takenAway();
    expect(sheet.onDismiss).not.toHaveBeenCalled();
  });

  test('the panel follows the finger, and slides back when its owner keeps it open', () => {
    const sheet = openSheet();
    sheet.grab();
    sheet.dragBy(200, 1000);
    expect(sheet.panelY()).toBe(200);
    // Jest's native driver never moves the value, so check the slide back starts.
    const spring = jest.spyOn(Animated, 'spring');
    sheet.letGo();
    expect(spring).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ toValue: 0 }));
    spring.mockRestore();
  });

  // e.g. a save lands while a finger is still on the handle.
  test('a sheet closed mid-drag still slides away', () => {
    const sheet = openSheet();
    sheet.grab();
    sheet.dragBy(50, 1000);
    sheet.hide();
    sheet.dragBy(60, 100);
    sheet.letGo();
    settle();
    expect(sheet.isMounted()).toBe(false);
    expect(sheet.onDismiss).not.toHaveBeenCalled();
  });
});
