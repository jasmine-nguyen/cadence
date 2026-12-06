import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Modal } from 'react-native';
// How did it feel (Expo Router owns app/, so its test lives here).
import Feedback from '../../../app/feedback';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => ({
  ...require('@/test-support/nativeMocks').safeAreaMock,
  SafeAreaView: require('react-native').View,
}));
jest.mock('@/state/store', () => ({ useStore: () => ({ signOut: jest.fn() }) }));
const mockBack = jest.fn();
jest.mock('expo-router', () => ({
  useRouter: () => ({ back: mockBack }),
  useLocalSearchParams: () => ({ workoutId: 'w1' }),
}));

beforeEach(() => {
  jest.useFakeTimers();
  mockBack.mockClear();
});
afterEach(() => jest.useRealTimers());

const textIn = (node: TestRenderer.ReactTestInstance) =>
  node
    .findAll((n) => typeof n.props.children === 'string')
    .map((n) => n.props.children as string)
    .join(' ');

function renderOpenFeedback() {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<Feedback />);
  });
  act(() => {
    jest.advanceTimersByTime(1000);
  });
  return tree;
}

const skip = (root: TestRenderer.ReactTestInstance) =>
  root.findAll(
    (n) => typeof n.props.onPress === 'function' && n.findAll((c) => c.props.children === 'Skip').length > 0,
  )[0];
const backdrop = (root: TestRenderer.ReactTestInstance) =>
  root.findAll((n) => n.props.accessibilityLabel === 'Dismiss' && typeof n.props.onPress === 'function')[0];

// [A4] Skip or a tap outside slides the sheet away first, then leaves the route once (never back twice, never mid-slide).
test.each([
  ['Skip', skip],
  ['a tap outside', backdrop],
])('%s closes How did it feel and leaves the route once the sheet has slid away', (_how, control) => {
  const tree = renderOpenFeedback();
  expect(textIn(tree.root)).toContain('How did it feel?');

  act(() => control(tree.root).props.onPress());
  expect(mockBack).not.toHaveBeenCalled();

  act(() => {
    jest.advanceTimersByTime(1000);
  });
  expect(tree.root.findAllByType(Modal)).toHaveLength(0);
  expect(mockBack).toHaveBeenCalledTimes(1);
});
