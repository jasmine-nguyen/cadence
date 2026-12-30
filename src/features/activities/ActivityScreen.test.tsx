import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { StyleSheet } from 'react-native';
import type { ActivityDetail as ActivityReply, EffortRating } from '@/state/types';
import { buttonsLabelled } from '@/test-support/rendered';
import { colors } from '@/theme';
// The past-run page (Expo Router owns app/, so its test lives here).
import ActivityDetail from '../../../app/activity/[id]';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockPush = jest.fn();
jest.mock('expo-router', () => ({
  useLocalSearchParams: () => ({ id: 'run-42' }),
  useRouter: () => ({ back: jest.fn(), push: mockPush }),
}));
jest.mock('@/state/store', () => ({ useStore: () => ({ settings: require('@/state/data').seedSettings }) }));
let mockActivity: ActivityReply;
jest.mock('@/api/useServerData', () => ({
  useServerData: () => ({ data: mockActivity, error: null, reload: jest.fn() }),
}));

function activity(effortRating?: EffortRating): ActivityReply {
  return {
    id: 'run-42', title: 'Easy run', type: 'run', dateLabel: 'Tue 8 Dec', distance: '3.10 km', movingTime: '30:00',
    avgPace: '9:40 /km', avgHr: '130', splits: [], units: 'km', ...(effortRating ? { effortRating } : {}),
  };
}

function render(a: ActivityReply) {
  mockActivity = a;
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<ActivityDetail />);
  });
  return tree;
}

/** The rendered "Felt …" tag's text nodes (JSX splits "Felt " and the label into an array of children). */
function feltTags(tree: TestRenderer.ReactTestRenderer) {
  return tree.root.findAll(
    (n) => typeof n.type === 'string' && Array.isArray(n.props.children) && n.props.children[0] === 'Felt ',
  );
}

// [A2] The tag names her five-step rating in the watch's wording, gold for Hard and Max Effort, green otherwise.
test.each([
  ['very_light', 'Felt very light', colors.accentGreen],
  ['light', 'Felt light', colors.accentGreen],
  ['moderate', 'Felt moderate', colors.accentGreen],
  ['hard', 'Felt hard', colors.gold],
  ['max_effort', 'Felt max effort', colors.gold],
] as const)('a run rated %s shows the tag "%s"', (rating, label, colour) => {
  const tree = render(activity(rating));
  const [tag, ...others] = feltTags(tree);
  expect(others).toHaveLength(0);
  expect(tag.props.children.join('')).toBe(label);
  expect(StyleSheet.flatten(tag.props.style).color).toBe(colour);
  act(() => tree.unmount());
});

// [A3] Changing a rating opens the sheet on what she saved; an unrated run shows no tag and opens it fresh.
test('the feedback button opens the sheet with her saved five-step rating, or none before she rates', () => {
  mockPush.mockClear();
  const rated = render(activity('max_effort'));
  act(() => buttonsLabelled(rated, 'Change how it felt')[0].props.onPress());
  expect(mockPush).toHaveBeenCalledWith({
    pathname: '/feedback',
    params: { workoutId: 'run-42', effortRating: 'max_effort' },
  });
  act(() => rated.unmount());

  mockPush.mockClear();
  const unrated = render(activity());
  expect(feltTags(unrated)).toHaveLength(0);
  act(() => buttonsLabelled(unrated, 'How did it feel?')[0].props.onPress());
  expect(mockPush).toHaveBeenCalledWith({ pathname: '/feedback', params: { workoutId: 'run-42' } });
  act(() => unrated.unmount());
});
