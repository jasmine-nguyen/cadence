import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import type { WorkoutDetailReply } from '@/api/server';
import { textIn } from '@/test-support/rendered';
// The run page (Expo Router owns app/, so its test lives here with the parts it shares with the strength page).
import WorkoutDetail from '../../../app/workout/index';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
jest.mock('expo-router', () => ({
  useRouter: () => ({ back: jest.fn() }),
  useLocalSearchParams: () => ({ id: 'intervals' }),
}));
jest.mock('@/features/useFocusOrForegroundEffect', () => require('@/test-support/nativeMocks').focusEffectMock);
jest.mock('@/state/store', () => ({ useStore: () => ({ settings: { units: 'km' }, signOut: jest.fn() }) }));
const mockFetch = jest.fn();
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchWorkout: (id: string) => mockFetch(id),
  fetchWeather: () => Promise.reject(new Error('offline')),
}));

const EASED_WHY = 'Your recovery has been low, so hard and long runs are easy until 27 Nov.';
const easedRun = (why: string | null): WorkoutDetailReply => ({
  id: 'intervals',
  type: 'run',
  title: 'Easy run',
  date: '2026-11-25',
  sessionType: 'easy_run',
  status: 'planned',
  skipReason: null,
  minutes: 30,
  distanceKm: null,
  week: { number: 2, total: 8 },
  canSkip: true,
  onWatchToday: false,
  blocks: [],
  easySession: true,
  why,
});

async function pageText(reply: WorkoutDetailReply) {
  mockFetch.mockResolvedValue(reply);
  let tree!: TestRenderer.ReactTestRenderer;
  await act(async () => {
    tree = TestRenderer.create(<WorkoutDetail />);
  });
  return textIn(tree.root);
}

describe('the run page', () => {
  it.each([
    ['an eased run says why', EASED_WHY, true],
    ['a run with no line shows no why', null, false],
  ] as const)('%s', async (_case, why, shown) => {
    const text = await pageText(easedRun(why));
    expect(text).toContain('Easy run');
    expect(text.includes('Why today')).toBe(shown);
    if (why) expect(text).toContain(why);
  });
});
