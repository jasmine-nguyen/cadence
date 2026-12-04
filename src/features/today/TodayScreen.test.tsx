import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import type { TodayReply } from '@/api/server';
import { Button, ProgressRing } from '@/components';
import { seedSettings } from '@/state/data';
// The Today screen (Expo Router owns app/, so its test lives here with its header).
import Today from '../../../app/(tabs)/index';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockPush = jest.fn();
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));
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

describe("Today screen's Nice work card on a finished day", () => {
  it("opens the done run's Activity page from Summary", () => {
    mockPush.mockClear();
    const tree = renderTodayScreen(completedReply(4, 4));
    const summary = tree.root.findAll((n) => n.type === Button && n.props.label === 'Summary');
    expect(summary).toHaveLength(1);
    expect(summary[0].props.onPress).toEqual(expect.any(Function));
    act(() => summary[0].props.onPress());
    expect(mockPush).toHaveBeenCalledWith('/activity/run-42');
  });

  it('shows no Summary on the seeded preview, which has no run to open', () => {
    // [A2] The dev switcher previews "completed" while the server's day is still planned: seed data, no real run.
    const tree = renderTodayScreen(completedReply(4, 4));
    mockStore.today = { ...completedReply(4, 4), state: 'planned' };
    act(() => tree.update(<Today />));
    expect(tree.root.findAll((n) => n.type === Button && n.props.label === 'Summary')).toHaveLength(0);
  });
});
