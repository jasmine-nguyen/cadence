import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Button } from '@/components';
// The check-in screen (Expo Router owns app/, so its test lives here).
import Checkin from '../../../app/checkin';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => ({
  ...require('@/test-support/nativeMocks').safeAreaMock,
  SafeAreaView: require('react-native').View,
}));
jest.mock('expo-router', () => ({ useRouter: () => ({ back: jest.fn(), replace: jest.fn() }) }));
// One store value for every render: a new signOut each time would reload the check-in forever.
const mockStore = { signOut: jest.fn() };
jest.mock('@/state/store', () => ({ useStore: () => mockStore }));
const mockFetchCheckIn = jest.fn();
const mockDismissCheckIn = jest.fn();
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchCheckIn: () => mockFetchCheckIn(),
  dismissCheckIn: () => mockDismissCheckIn(),
}));

const textIn = (node: TestRenderer.ReactTestInstance) =>
  node
    .findAll((n) => typeof n.props.children === 'string')
    .map((n) => n.props.children as string)
    .join(' ');

async function renderCheckin() {
  let tree!: TestRenderer.ReactTestRenderer;
  await act(async () => {
    tree = TestRenderer.create(<Checkin />);
  });
  return tree.root;
}

// A failed "keep my plan" save keeps her on the check-in and says so, with the questions still there.
test('the check-in shows its questions and a couldn’t-save message when closing fails to save', async () => {
  mockFetchCheckIn.mockResolvedValue({ checkIn: { due: true, missedInARow: 2 }, latest: null });
  mockDismissCheckIn.mockRejectedValue(new Error('offline'));
  const root = await renderCheckin();
  const close = root.findAll(
    (n) => n.props.accessibilityLabel === 'Dismiss' && typeof n.props.onPress === 'function',
  )[0];
  await act(async () => close.props.onPress());
  expect(textIn(root)).toContain('A niggle or minor injury');
  expect(textIn(root)).toContain("Couldn't save that");
  expect(root.findAllByType(Button).map((b) => b.props.label)).toContain('Adjust my plan');
});
