import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Keyboard, ScrollView, Text } from 'react-native';
import { ScreenScroll } from '@/components/Screen';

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
