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

function isInside(node: TestRenderer.ReactTestInstance, ancestorType: unknown) {
  for (let p = node.parent; p; p = p.parent) if (p.type === ancestorType) return true;
  return false;
}

describe.each([
  ['the run page', () => <WorkoutDetail />],
  ['the past-run page', () => <ActivityDetail />],
])('the top shading on %s', (_name, screen) => {
  // Pinned to the screen, scrolled cards slid over it and its edge cut through them.
  it('scrolls with the title: every shading layer is inside the scroll content', () => {
    const tree = render(screen());
    const layers = tree.root.findAllByType(LinearGradient);
    expect(layers.length).toBeGreaterThan(0);
    // Counted, not listed: a failing list would print whole render trees.
    expect(layers.filter((l) => !isInside(l, ScrollView)).length).toBe(0);
  });

  // A diagonal fade reaches the page colour only at the bottom-right corner: the rest of the edge is a green line.
  it('fades top to bottom into the page colour along its whole bottom edge', () => {
    const tree = render(screen());
    const vertical = tree.root.findAllByType(LinearGradient).filter((l) => {
      const { start, end, colors: stops, locations } = l.props;
      const lastLocation = locations ? locations[locations.length - 1] : 1;
      return (
        start?.x === end?.x &&
        (end?.y ?? 1) > (start?.y ?? 0) &&
        stops[stops.length - 1] === colors.bg &&
        lastLocation === 1
      );
    });
    expect(vertical.length).toBeGreaterThan(0);
  });

  // On the Duo's inner screen the shading stays full width: only the cards sit in the centred column.
  it('keeps the scroll content full width so the shading spans the screen', () => {
    const tree = render(screen());
    const content = StyleSheet.flatten(tree.root.findByType(ScrollView).props.contentContainerStyle) ?? {};
    expect(content.maxWidth).toBeUndefined();
  });

  // [A1] Nested in the cards' centred column, the shading would shrink to 640 pt on the Duo's inner screen.
  it('draws the shading outside the centred column', () => {
    const tree = render(screen());
    const scroll = tree.root.findByType(ScrollView);
    const fullWidth = tree.root.findAllByType(HeroGradient).filter((l) => {
      for (let p = l.parent; p && p !== scroll; p = p.parent) {
        if (StyleSheet.flatten(p.props.style)?.maxWidth !== undefined) return false;
      }
      return true;
    });
    expect(fullWidth.length).toBe(1);
  });
});

// [A2] The fade must start from the page colour itself: any other colour at 0 alpha tints the middle (a band on iOS).
it('starts the vertical fade from the page colour, fully transparent', () => {
  const tree = render(<HeroGradient height={210} />);
  const fade = tree.root.findAllByType(LinearGradient).find((l) => l.props.start.x === l.props.end.x);
  const hex = colors.bg.replace('#', '');
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(hex.slice(i, i + 2), 16));
  expect(String(fade?.props.colors[0]).replace(/\s/g, '')).toBe(`rgba(${r},${g},${b},0)`);
});

describe('HeroGradient', () => {
  // The vertical fade goes on top: the tint keeps each screen's current look.
  it.each([
    ['by default', undefined, [0, 0.55, 1]],
    ['when the screen passes its own', [0, 0.6, 1], [0, 0.6, 1]],
  ])('keeps the diagonal tint at the given stops %s', (_name, locations, expected) => {
    const tree = render(<HeroGradient height={210} locations={locations} />);
    const tint = tree.root.findAllByType(LinearGradient).find((l) => l.props.start.x !== l.props.end.x);
    expect(tint?.props.locations).toEqual(expected);
  });
});
