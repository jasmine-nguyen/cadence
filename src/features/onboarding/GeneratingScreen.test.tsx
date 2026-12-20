import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { ServerLoadState } from '@/components';
import { buttonsLabelled } from '@/test-support/rendered';
import { SHARED_REFUSALS } from '@/features/refusalMessages';
// The Generating screen (Expo Router owns app/, so its test lives here with its hook).
import Generating from '../../../app/generating';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockDismissTo = jest.fn();
let mockParams: { runsOnly?: string } = {};
jest.mock('expo-router', () => ({
  useRouter: () => ({ dismissTo: mockDismissTo, replace: jest.fn() }),
  useLocalSearchParams: () => mockParams,
}));
const mockLoadToday = jest.fn(async () => {});
jest.mock('@/state/store', () => ({
  useStore: () => ({
    onboarding: { goal: { type: '5k', runDaysPerWeek: 4 } },
    activateNewPlan: jest.fn(),
    loadToday: mockLoadToday,
  }),
}));
const mockRetry = jest.fn();
let mockState = 'failed';
const mockUsePlanGeneration = jest.fn();
beforeEach(() => {
  mockState = 'failed';
  mockParams = {};
  mockRetry.mockClear();
  mockUsePlanGeneration.mockReset().mockImplementation(() => ({
    state: mockState, step: 'analysing', unreachable: false, retry: mockRetry,
  }));
});
jest.mock('@/features/onboarding/planGeneration', () => ({
  ...jest.requireActual('@/features/onboarding/planGeneration'),
  usePlanGeneration: (...args: unknown[]) => mockUsePlanGeneration(...args),
}));

function renderGenerating(): TestRenderer.ReactTestRenderer {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<Generating />);
  });
  return tree;
}

test("a failed first build offers a way to Today, not only another (paid) build", async () => {
  const tree = renderGenerating();
  const leave = buttonsLabelled(tree, 'Go to Today');
  expect(leave).toHaveLength(1);

  await act(async () => leave[0].props.onPress());

  expect(mockLoadToday).toHaveBeenCalled();
  expect(mockDismissTo).toHaveBeenCalledWith('/(tabs)');
  expect(mockRetry).not.toHaveBeenCalled();
});

// The build ends done once the plan is saved (the watch gets it just after): Generating always opens Today.
test('a finished build opens Today straight away', async () => {
  mockState = 'done';
  mockLoadToday.mockClear();
  mockDismissTo.mockClear();

  await act(async () => {
    TestRenderer.create(<Generating />);
  });

  expect(mockLoadToday).toHaveBeenCalled();
  expect(mockDismissTo).toHaveBeenCalledWith('/(tabs)');
});

test.each(['checkInRunning', 'paceChangeRunning'] as const)(
  'a build refused while the coach works (%s) says so, in the shared words, and can try again',
  async (state) => {
    mockState = state;
    const tree = renderGenerating();
    const { empty } = tree.root.findByType(ServerLoadState).props;
    expect(empty).toMatchObject(SHARED_REFUSALS[state]);
    expect(empty.action.label).toBe('Try again');

    await act(async () => empty.action.onPress());

    expect(mockRetry).toHaveBeenCalled();
  },
);

// [A4] Step 4 opens Generating with runsOnly=1 when Speediance isn't connected: only then does the build ask for
// no strength days (her step-3 choice is sent otherwise).
test.each([
  [{ runsOnly: '1' }, true],
  [{}, false],
])('Generating opened with %j builds runs only: %s', (params, runsOnly) => {
  mockParams = params;
  renderGenerating();
  expect(mockUsePlanGeneration).toHaveBeenLastCalledWith(runsOnly);
});
