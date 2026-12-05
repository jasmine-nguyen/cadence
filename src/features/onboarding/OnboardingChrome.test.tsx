import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { KeyboardAvoidingView, ScrollView, StyleSheet, Text } from 'react-native';
import { OnboardingChrome } from '@/features/onboarding/OnboardingChrome';
import { Button } from '@/components';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);

function renderChrome() {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(
      <OnboardingChrome step={1} title="About you" subtitle="A few details" ctaLabel="Continue" onContinue={() => {}}>
        <Text testID="height-field">Height</Text>
      </OnboardingChrome>,
    );
  });
  return tree;
}

// On "About you" the lowest field and Continue must both stay above the keyboard: the body scrolls,
// and Continue follows it inside a keyboard-avoiding view instead of being pinned to the screen bottom.
test('the onboarding body scrolls and Continue sits after it, lifted above the keyboard', () => {
  const tree = renderChrome();
  const lifts = tree.root.findAllByType(KeyboardAvoidingView);
  expect(lifts).toHaveLength(1);
  const lift = lifts[0];
  const scroll = lift.findByType(ScrollView);
  expect(scroll.findAll((n) => n.props.testID === 'height-field').length).toBeGreaterThan(0);

  const cta = lift.findByType(Button);
  expect(scroll.findAllByType(Button)).toHaveLength(0);
  let node: TestRenderer.ReactTestInstance | null = cta.parent;
  while (node && node !== lift) {
    expect(StyleSheet.flatten(node.props.style)?.position).not.toBe('absolute');
    node = node.parent;
  }
});
