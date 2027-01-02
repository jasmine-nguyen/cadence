import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { buttonsLabelled, textIn } from '@/test-support/rendered';
import type { OnboardingState } from '@/state/types';
// Onboarding step 4 (Expo Router owns app/, so its test lives here with the onboarding features).
import OnboardingStrength from '../../../app/onboarding/strength';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockPush = jest.fn();
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush, back: jest.fn() }) }));
let mockGoal: OnboardingState['goal'] = {};
const mockSetOnboarding = jest.fn();
jest.mock('@/state/store', () => ({
  useStore: () => ({ onboarding: { goal: mockGoal }, setOnboarding: mockSetOnboarding }),
}));

function render(goal: OnboardingState['goal']) {
  mockGoal = goal;
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<OnboardingStrength />);
  });
  return tree;
}

const LEG_NOTE = /most weeks have room for one light leg day/;

test('with no strength days it asks only for the days, and Continue opens the accounts', () => {
  const tree = render({ runDaysPerWeek: 4, strengthDaysPerWeek: 0 });
  expect(textIn(tree.root)).not.toMatch(/What do you want from strength/);
  act(() => buttonsLabelled(tree, 'Continue')[0].props.onPress());
  expect(mockPush).toHaveBeenCalledWith('/onboarding/accounts');
});

test('picking tone saves it and keeps her other goal answers', () => {
  const goal = { runDaysPerWeek: 3, strengthDaysPerWeek: 2 };
  const tree = render(goal);
  const card = tree.root.findAll(
    (n) => n.props.accessibilityRole === 'radio' && !!n.props.onPress && textIn(n).includes('Tone without bulk'),
  )[0];
  act(() => card.props.onPress());
  const update = mockSetOnboarding.mock.calls[0][0];
  expect(update({ goal }).goal).toEqual({ ...goal, strengthGoal: 'tone' });
});

test.each([[4, true], [3, false]])('with %i run days the leg day note shows: %p', (runDaysPerWeek, shown) => {
  expect(LEG_NOTE.test(textIn(render({ runDaysPerWeek, strengthDaysPerWeek: 2 }).root))).toBe(shown);
});
