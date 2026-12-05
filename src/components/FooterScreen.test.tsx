import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { KeyboardAvoidingView, ScrollView, Text } from 'react-native';
import { FooterScreen } from '@/components/FooterScreen';

const hasTestID = (id: string) => (n: TestRenderer.ReactTestInstance) => n.props.testID === id;

// Verify's New password field scrolls while the Verify button stays outside the scroll, lifted above the keyboard.
test('the body scrolls and the footer sits after it, both inside a keyboard-avoiding view', () => {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <FooterScreen footer={<Text testID="footer">Verify</Text>}>
        <Text testID="field">New password</Text>
      </FooterScreen>,
    );
  });
  const lift = tree.root.findByType(KeyboardAvoidingView);
  const scroll = lift.findByType(ScrollView);
  expect(scroll.findAll(hasTestID('field')).length).toBeGreaterThan(0);
  expect(scroll.findAll(hasTestID('footer'))).toHaveLength(0);
  expect(lift.findAll(hasTestID('footer')).length).toBeGreaterThan(0);
  // The lift already makes room; the scroll's own keyboard insets would double the gap.
  expect(scroll.props.automaticallyAdjustKeyboardInsets).toBe(false);
});
