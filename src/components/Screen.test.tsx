import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Dimensions, Keyboard, ScrollView, Text, TextInput } from 'react-native';
import { Screen, ScreenScroll } from '@/components/Screen';

jest.mock('react-native-safe-area-context', () => ({
  ...require('@/test-support/nativeMocks').safeAreaMock,
  SafeAreaView: require('react-native').View,
}));

function scrollProps(props: Partial<React.ComponentProps<typeof ScreenScroll>> = {}) {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <ScreenScroll {...props}>
        <Text>Password</Text>
      </ScreenScroll>,
    );
  });
  return tree.root.findByType(ScrollView).props;
}

// The shared scroll body makes room for the keyboard, so a focused field (Login's password) isn't hidden under it.
test('the shared scroll body moves its content clear of the keyboard by default', () => {
  expect(scrollProps().automaticallyAdjustKeyboardInsets).toBe(true);
});

test('a screen can turn the keyboard room off on the shared scroll body', () => {
  expect(scrollProps({ automaticallyAdjustKeyboardInsets: false }).automaticallyAdjustKeyboardInsets).toBe(false);
});

// Login's Continue is its last item: on a small phone it sat under the keyboard below the focused Password.
test('a form that keeps its end above the keyboard scrolls to the end when the keyboard opens', () => {
  let keyboardDidShow!: () => void;
  const addListener = jest.spyOn(Keyboard, 'addListener').mockImplementation(((_event: string, handler: () => void) => {
    keyboardDidShow = handler;
    return { remove: jest.fn() };
  }) as unknown as typeof Keyboard.addListener);
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <ScreenScroll keepEndAboveKeyboard>
        <Text>Continue</Text>
      </ScreenScroll>,
    );
  });
  const scroll = tree.root.findByType(ScrollView);
  // The test setup's scroll view shares one scrollToEnd mock across instances: give this one its own.
  const scrollToEnd = jest.fn();
  scroll.instance.scrollToEnd = scrollToEnd;
  act(() => keyboardDidShow());
  expect(addListener).toHaveBeenCalledWith('keyboardDidShow', expect.any(Function));
  expect(scrollToEnd).toHaveBeenCalled();
  addListener.mockRestore();
});

// The Duo's window sizes in points: closed (outer screen) and opened (inner screen, landscape).
const DUO_OUTER = { width: 466, height: 678 };
const DUO_INNER = { width: 951, height: 669 };
const TEST_DEFAULT_WINDOW = Dimensions.get('window');

function setWindow(size: { width: number; height: number }) {
  const metrics = { ...size, scale: 3, fontScale: 1 };
  act(() => Dimensions.set({ window: metrics, screen: metrics }));
}

afterAll(() => setWindow(TEST_DEFAULT_WINDOW));

function TypedField() {
  const [value, setValue] = React.useState('');
  return <TextInput value={value} onChangeText={setValue} />;
}

// [A2] Folding mid-typing (Login) keeps what she typed: the window change doesn't remount the screen's children.
test('text typed on a screen survives folding and unfolding the phone', () => {
  setWindow(DUO_OUTER);
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <Screen>
        <TypedField />
      </Screen>,
    );
  });
  act(() => tree.root.findByType(TextInput).props.onChangeText('jas@example.com'));
  setWindow(DUO_INNER);
  setWindow(DUO_OUTER);
  setWindow(DUO_INNER);
  expect(tree.root.findByType(TextInput).props.value).toBe('jas@example.com');
  act(() => tree.unmount());
});

