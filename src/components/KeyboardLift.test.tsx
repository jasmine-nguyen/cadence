import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { KeyboardAvoidingView, Text } from 'react-native';
import { KeyboardLift } from '@/components/KeyboardLift';

// A sheet's home-bar padding may sit behind the keyboard, so the lift is that much smaller, not bigger.
test('points allowed behind the keyboard lower the lift by that much', () => {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<KeyboardLift hiddenBehindKeyboard={34}><Text>Save</Text></KeyboardLift>);
  });
  expect(tree.root.findByType(KeyboardAvoidingView).props.keyboardVerticalOffset).toBe(-34);
});
