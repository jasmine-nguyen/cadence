import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { Button } from '@/components';
// The Generating screen (Expo Router owns app/, so its test lives here with its hook).
import Generating from '../../../app/generating';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockDismissTo = jest.fn();
jest.mock('expo-router', () => ({ useRouter: () => ({ dismissTo: mockDismissTo, replace: jest.fn() }) }));
const mockLoadToday = jest.fn(async () => {});
jest.mock('@/state/store', () => ({
  useStore: () => ({
    onboarding: { goal: { type: '5k', runDaysPerWeek: 4 } },
    activateNewPlan: jest.fn(),
    loadToday: mockLoadToday,
  }),
}));
const mockRetry = jest.fn();
jest.mock('@/features/onboarding/planGeneration', () => ({
  ...jest.requireActual('@/features/onboarding/planGeneration'),
  usePlanGeneration: () => ({ state: 'failed', step: 'analysing', unreachable: false, watchSynced: undefined, retry: mockRetry }),
}));

test("a failed first build offers a way to Today, not only another (paid) build", async () => {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<Generating />);
  });
  const leave = tree.root.findAll((n) => n.type === Button && n.props.label === 'Go to Today');
  expect(leave).toHaveLength(1);

  await act(async () => leave[0].props.onPress());

  expect(mockLoadToday).toHaveBeenCalled();
  expect(mockDismissTo).toHaveBeenCalledWith('/(tabs)');
  expect(mockRetry).not.toHaveBeenCalled();
});
