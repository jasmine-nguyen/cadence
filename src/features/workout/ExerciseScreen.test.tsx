import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { ServerError } from '@/api/server';
import { textIn } from '@/test-support/rendered';
// The exercise page (Expo Router owns app/, so its test lives here with the strength page's).
import ExerciseHistory from '../../../app/workout/exercise';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
jest.mock('expo-router', () => ({
  useRouter: () => ({ back: jest.fn(), push: jest.fn() }),
  useLocalSearchParams: () => ({ id: '202' }),
}));
jest.mock('@/features/useFocusOrForegroundEffect', () => require('@/test-support/nativeMocks').focusEffectMock);
const mockStore = { signOut: jest.fn(async () => {}), loadToday: jest.fn(async () => {}) };
jest.mock('@/state/store', () => ({ useStore: () => mockStore }));
const mockFetch = jest.fn();
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchExerciseHistory: (id: unknown) => mockFetch(id),
}));

// Her Seated Row as GET /strength/exercises/{id} gives it: newest session first in `recent`.
const seatedRow = (extra: Record<string, unknown> = {}) => ({
  id: 202,
  title: 'Seated Row',
  best: { weightKg: 6, reps: 10, date: '2026-11-16' },
  points: [
    { date: '2026-11-02', weightKg: 4, reps: 10 },
    { date: '2026-11-09', weightKg: 5, reps: 10 },
    { date: '2026-11-16', weightKg: 6, reps: 10 },
  ],
  recent: [
    { workoutId: 'c', date: '2026-11-16', sets: [{ reps: null, weightKg: 0 }, { reps: 10, weightKg: 6 }] },
    { workoutId: 'b', date: '2026-11-09', sets: [{ reps: 12, weightKg: 5 }] },
    { workoutId: 'a', date: '2026-11-02', sets: [{ reps: 10, weightKg: 4 }] },
  ],
  sessionsNeeded: 0,
  ...extra,
});

async function renderPage(reply: unknown) {
  mockFetch.mockImplementation(async () => {
    if (reply instanceof Error) throw reply;
    return reply;
  });
  let tree!: TestRenderer.ReactTestRenderer;
  await act(async () => {
    tree = TestRenderer.create(<ExerciseHistory />);
  });
  return textIn(tree.root);
}

beforeEach(() => jest.clearAllMocks());

describe('the exercise page', () => {
  it('shows her best set, her weight over time and her last sessions, with uncounted reps never a 0', async () => {
    const text = await renderPage(seatedRow());
    expect(String(mockFetch.mock.calls[0][0])).toBe('202');
    for (const line of [
      'Seated Row', 'Best set: 6 kg × 10', 'Weight and reps over time',
      'Bodyweight · not counted', '1 × 10 reps @ 6 kg', '1 × 12 reps @ 5 kg', '1 × 10 reps @ 4 kg',
      // [A2] the chart: each session's best set under its date
      '2 Nov', '4 kg × 10', '16 Nov', '6 kg × 10',
    ]) expect(text).toContain(line);
    expect(text).not.toMatch(/\b0 reps/); // a standalone 0, not the end of "10 reps"
    expect(text).not.toContain('Progress shows after');
    expect(text).not.toContain('per hand');
  });

  it.each([
    ['a bodyweight exercise', seatedRow({ best: { weightKg: 0, reps: 14, date: '2026-11-16' } }), 'Best set: 14 reps'],
    [
      'too few sessions',
      seatedRow({ points: seatedRow().points.slice(0, 1), recent: seatedRow().recent.slice(2), sessionsNeeded: 2 }),
      'Progress shows after 2 more sessions of the same exercise',
    ],
    ['an exercise she has never done', new ServerError(404), 'No sessions of this exercise yet'],
  ])('%s says so', async (_case, reply, line) => {
    expect(await renderPage(reply)).toContain(line);
  });

  // [A3] Only uncounted bodyweight sets so far: no best set or chart, her sessions still listed, nothing reads as 0.
  it('an exercise with no counted reps yet lists her sessions without a best set, a chart or a 0', async () => {
    const text = await renderPage(
      seatedRow({
        title: 'Plank',
        best: null,
        points: [],
        recent: [{ workoutId: 'a', date: '2026-11-02', sets: [{ reps: null, weightKg: 0 }] }],
        sessionsNeeded: 3,
      }),
    );
    for (const line of ['Plank', 'Bodyweight · not counted', 'Progress shows after 3 more sessions of the same exercise'])
      expect(text).toContain(line);
    expect(text).not.toContain('Best set');
    expect(text).not.toContain('Weight and reps over time');
    expect(text).not.toMatch(/\b0 (reps|kg)/);
  });
});
