import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { ScrollView, Text } from 'react-native';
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
