import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import type { TodayReply } from '@/api/server';
import { ProgressRing } from '@/components';
import { seedSettings } from '@/state/data';
// The Today screen (Expo Router owns app/, so its test lives here with its header).
import Today from '../../../app/(tabs)/index';

// lucide ships ESM Jest doesn't transform; the icons don't matter here.
jest.mock('@/components/icons', () => new Proxy({}, { get: () => () => null }));
jest.mock('react-native-safe-area-context', () => ({
  useSafeAreaInsets: () => ({ top: 0, bottom: 0, left: 0, right: 0 }),
}));
jest.mock('expo-router', () => ({ useRouter: () => ({ push: jest.fn() }) }));
jest.mock('@/features/useFocusOrForegroundEffect', () => ({ useFocusOrForegroundEffect: () => {} }));
jest.mock('@/features/useWeather', () => ({ useWeather: () => null }));
jest.mock('@/features/usePlanPause', () => ({ usePlanPause: () => ({ resume: jest.fn(), busy: false }) }));
jest.mock('@/state/store', () => ({ useStore: () => mockStore }));

let mockStore: Record<string, unknown>;

/** A finished day: today's run done, and every run of the week (`done` of `total`) done or not. */
function completedReply(done: number, total: number): TodayReply {
  return {
    state: 'completed',
    week: { number: 2, total: 8, workoutsDone: done, workoutsTotal: total, minutesDone: 120, minutesPlanned: 120 },
    strip: [{ date: '2026-11-25', isToday: true, dot: 'done' }],
    workout: {
      id: 'run-42',
      title: 'Easy run',
      sessionType: 'easy_run',
      date: '2026-11-25',
      minutes: 30,
      distanceKm: null,
      why: null,
      status: 'done',
    },
    result: { distanceKm: 3.1, durationS: 1800, avgPaceSPerKm: 580 },
    checkIn: null,
    targetDate: null,
  };
}

function renderTodayScreen(reply: TodayReply) {
  mockStore = {
    todayState: reply.state,
    today: reply,
    todayLoadFailed: false,
    loadToday: jest.fn(),
    setTodayState: jest.fn(),
    journey: { weeksTotal: 8 },
    celebrationSeen: true,
    markCelebrationSeen: jest.fn(),
    settings: seedSettings,
  };
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<Today />);
  });
  return tree;
}

describe("Today screen's header on a finished day", () => {
  it.each([
    [4, 4, 1],
    [1, 4, 0.25],
  ])('fills the week ring with %i of %i runs done to %p', (done, total, fill) => {
    const tree = renderTodayScreen(completedReply(done, total));
    expect(tree.root.findByType(ProgressRing).props.progress).toBe(fill);
  });
});
