import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { ScrollView, StyleSheet } from 'react-native';
import { LinearGradient } from 'expo-linear-gradient';
import type { ActivityDetail as ActivityReply } from '@/state/types';
import { colors } from '@/theme';
import { HeroGradient } from './HeroGradient';
// The two screens with the hero shading (Expo Router owns app/, so their checks live here).
import WorkoutDetail from '../../app/workout/index';
import ActivityDetail from '../../app/activity/[id]';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
jest.mock('expo-router', () => ({
  useLocalSearchParams: () => ({}),
  useRouter: () => ({ back: jest.fn(), push: jest.fn() }),
}));
jest.mock('@/features/useWeather', () => ({ useWeather: () => null }));
jest.mock('@/state/store', () => ({ useStore: () => ({ settings: require('@/state/data').seedSettings }) }));
jest.mock('@/api/useServerData', () => ({
  useServerData: () => ({ data: mockActivity, error: null, reload: jest.fn() }),
}));

const mockActivity: ActivityReply = {
  id: 'run-42',
  title: 'Easy run',
  type: 'run',
  dateLabel: 'Tue 8 Dec',
  distance: '3.10 km',
  movingTime: '30:00',
  avgPace: '9:40 /km',
  avgHr: '130',
  felt: 'easy',
  splits: [],
  units: 'km',
};

function render(element: React.ReactElement) {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(element);
  });
  return tree;
}

describe.each([
  ['the run page', () => <WorkoutDetail />],
  ['the past-run page', () => <ActivityDetail />],
])('the top shading on %s', (_name, screen) => {
  // Pinned to the screen, scrolled cards slid over it and its edge cut through them. Nested in the cards'
  // centred column, it would shrink to 640 pt on the Duo's inner screen.
  it('sits inside the scroll content, outside the centred column', () => {
    const tree = render(screen());
    const scroll = tree.root.findByType(ScrollView);
    const [shading, ...others] = tree.root.findAllByType(HeroGradient);
    expect(others).toHaveLength(0);
    let p = shading.parent;
    for (; p && p !== scroll; p = p.parent) expect(StyleSheet.flatten(p.props.style)?.maxWidth).toBeUndefined();
    expect(p).toBe(scroll);
  });

  // On the Duo's inner screen the shading stays full width: only the cards sit in the centred column.
  it('keeps the scroll content full width so the shading spans the screen', () => {
    const tree = render(screen());
    const content = StyleSheet.flatten(tree.root.findByType(ScrollView).props.contentContainerStyle) ?? {};
    expect(content.maxWidth).toBeUndefined();
  });
});

// A diagonal fade reaches the page colour only at the bottom-right corner: the rest of the edge is a green line.
// The fade starts from the page colour itself: any other colour at 0 alpha tints the middle (a band on iOS).
it('fades top to bottom from the clear page colour to the page colour', () => {
  const tree = render(<HeroGradient height={210} />);
  const fade = tree.root.findAllByType(LinearGradient).find((l) => l.props.start.x === l.props.end.x);
  const hex = colors.bg.replace('#', '');
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16));
  expect(fade?.props.end.y).toBeGreaterThan(fade?.props.start.y);
  expect(fade?.props.colors).toEqual([`rgba(${r},${g},${b},0)`, colors.bg]);
  expect(fade?.props.locations.at(-1)).toBe(1);
});
