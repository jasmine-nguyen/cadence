import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { buttonsLabelled, pressableLabelled, textIn } from '@/test-support/rendered';
import { Modal } from 'react-native';
import { postFeedback } from '@/api/server';
// How did it feel (Expo Router owns app/, so its test lives here).
import Feedback from '../../../app/feedback';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
jest.mock('@/state/store', () => ({ useStore: () => ({ signOut: jest.fn() }) }));
const mockBack = jest.fn();
jest.mock('expo-router', () => ({
  useRouter: () => ({ back: mockBack }),
  useLocalSearchParams: () => mockParams,
}));
let mockParams: Record<string, string> = { workoutId: 'w1' };
jest.mock('@/api/server', () => ({ postFeedback: jest.fn(), loginRefused: () => false }));

beforeEach(() => {
  jest.useFakeTimers();
  mockBack.mockClear();
  mockParams = { workoutId: 'w1' };
  jest.mocked(postFeedback).mockReset().mockResolvedValue({
    effortRating: 'light',
    felt: 'easy',
    note: null,
    nextUp: { date: '2026-11-27', title: 'Intervals', minutes: 30 },
  });
});
afterEach(() => jest.useRealTimers());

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
const backdrop = (root: TestRenderer.ReactTestInstance) => pressableLabelled(root, 'Dismiss');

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

// "Something hurts" is sent when it's on, or when she turned it off; else it's left out, so an earlier report stays.
test.each([
  ['never touched', {}, 0, ['w1', 'moderate', null, undefined], 'Logged — nice work'],
  ['turned on', {}, 1, ['w1', 'moderate', null, true], 'Logged — take it easy'],
  [
    'opened from a run she said hurt, then turned off',
    { effortRating: 'max_effort', note: 'knee sore', hurts: '1' },
    1,
    ['w1', 'max_effort', 'knee sore', false],
    'Logged — nice work',
  ],
])('Something hurts, %s', async (_how, saved, taps, sent, heading) => {
  mockParams = { workoutId: 'w1', ...saved };
  const tree = renderOpenFeedback();
  for (let i = 0; i < taps; i++) act(() => pressableLabelled(tree.root, 'Something hurts').props.onPress());

  await act(async () => buttonsLabelled(tree, 'Save feedback')[0].props.onPress());

  expect(postFeedback).toHaveBeenCalledWith(...sent);
  expect(textIn(tree.root)).toContain(heading);
});

// The watch's five steps, as one row of emoji: each named for screen readers, only the picked one's label on screen.
const WATCH_SCALE = ['Very Light', 'Light', 'Moderate', 'Hard', 'Max Effort'];

function ratingLabelsInOrder(root: TestRenderer.ReactTestInstance) {
  const labels = root
    .findAll((n) => WATCH_SCALE.includes(n.props.accessibilityLabel) && typeof n.props.onPress === 'function')
    .map((n) => n.props.accessibilityLabel as string);
  return labels.filter((label, i) => labels.indexOf(label) === i);
}

function shownRatingLabels(root: TestRenderer.ReactTestInstance) {
  const shown = root.findAll((n) => typeof n.props.children === 'string').map((n) => n.props.children as string);
  return WATCH_SCALE.filter((label) => shown.includes(label));
}

test('she rates a run on the watch five-step scale by tapping an emoji, and the save sends that rating', async () => {
  const tree = renderOpenFeedback();

  expect(ratingLabelsInOrder(tree.root)).toEqual(WATCH_SCALE);
  expect(shownRatingLabels(tree.root)).toEqual(['Moderate']);

  act(() => pressableLabelled(tree.root, 'Max Effort').props.onPress());
  expect(shownRatingLabels(tree.root)).toEqual(['Max Effort']);
  expect(pressableLabelled(tree.root, 'Max Effort').props.accessibilityState).toMatchObject({ selected: true });

  await act(async () => buttonsLabelled(tree, 'Save feedback')[0].props.onPress());

  expect(postFeedback).toHaveBeenCalledWith('w1', 'max_effort', null, undefined);
});

// [A4] Opened from a run she rated before, the sheet starts on that rating; the saved screen names it in the watch's words.
test('opened on a saved Very Light, the sheet picks it, and saving says she marked it very light', async () => {
  mockParams = { workoutId: 'w1', effortRating: 'very_light' };
  const tree = renderOpenFeedback();

  expect(shownRatingLabels(tree.root)).toEqual(['Very Light']);
  expect(pressableLabelled(tree.root, 'Very Light').props.accessibilityState).toMatchObject({ selected: true });
  expect(pressableLabelled(tree.root, 'Moderate').props.accessibilityState).toMatchObject({ selected: false });

  await act(async () => buttonsLabelled(tree, 'Save feedback')[0].props.onPress());

  expect(postFeedback).toHaveBeenCalledWith('w1', 'very_light', null, undefined);
  expect(textIn(tree.root)).toContain('very light');
});
