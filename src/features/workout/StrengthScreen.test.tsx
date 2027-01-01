import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { ServerError, type StrengthDetailReply } from '@/api/server';
import { pressableLabelled, textIn } from '@/test-support/rendered';
import { strengthSet } from '@/test-support/strengthSets';
import { SkipSheet } from '@/features/workout/SkipSheet';
// The strength page (Expo Router owns app/, so its test lives here with the parts it shares with the run page).
import StrengthDetail from '../../../app/workout/strength';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
const mockBack = jest.fn();
const mockPush = jest.fn();
jest.mock('expo-router', () => ({
  useRouter: () => ({ back: mockBack, push: mockPush }),
  useLocalSearchParams: () => ({ id: 'legs-1' }),
}));
jest.mock('@/features/useFocusOrForegroundEffect', () => require('@/test-support/nativeMocks').focusEffectMock);
const mockStore = { signOut: jest.fn(async () => {}), loadToday: jest.fn(async () => {}) };
jest.mock('@/state/store', () => ({ useStore: () => mockStore }));
const mockFetch = jest.fn();
const mockDone = jest.fn();
const mockSkip = jest.fn();
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchStrengthDay: (id: string) => mockFetch(id),
  markStrengthDone: (id: string) => mockDone(id),
  skipStrengthDay: (id: string, reason: string) => mockSkip(id, reason),
}));

const legDay = (extra: Partial<StrengthDetailReply> = {}): StrengthDetailReply => ({
  id: 'legs-1',
  title: 'Leg strength',
  status: 'today',
  date: '2026-12-25',
  week: { number: 2, total: 8 },
  minutes: 30,
  why: 'Strong legs make easy runs easier.',
  canSkip: true,
  canMarkDone: true,
  exercises: [
    { id: 201, title: 'Jumping Jack', sets: [strengthSet(20, 0, 0)] },
    { id: 202, title: 'Barbell Back Squat', sets: [strengthSet(10, 10, 90), strengthSet(10, 10, 90), strengthSet(10, 10, 120)] },
  ],
  ...extra,
});

async function renderPage(reply: StrengthDetailReply | Error) {
  mockFetch.mockImplementation(async () => {
    if (reply instanceof Error) throw reply;
    return reply;
  });
  let tree!: TestRenderer.ReactTestRenderer;
  await act(async () => {
    tree = TestRenderer.create(<StrengthDetail />);
  });
  return tree;
}

const labels = (tree: TestRenderer.ReactTestRenderer) => textIn(tree.root);

beforeEach(() => jest.clearAllMocks());

describe('the strength page', () => {
  it('shows the day, why, and each exercise with its sets and rest', async () => {
    const text = labels(await renderPage(legDay()));
    expect(mockFetch).toHaveBeenCalledWith('legs-1');
    for (const line of [
      'Week 2', '25 DEC 2026', 'FRI', 'Leg strength', 'Strength · ~30 min', 'Strong legs make easy runs easier.',
      'Jumping Jack', '1 × 20 · bodyweight', 'Barbell Back Squat',
      '2 × 10 @ 10 kg', '90 s rest', '1 × 10 @ 10 kg', '120 s rest', // equal sets with another rest stay apart
    ]) expect(text).toContain(line);
  });

  it("an upcoming day says under an exercise why its weight changed, and the others say nothing", async () => {
    const reply = {
      ...legDay({ status: 'upcoming', canMarkDone: false }),
      progress: { '202': 'Up to 5.5 kg: you hit every rep last time.' },
    } as StrengthDetailReply;
    const text = labels(await renderPage(reply));
    const line = 'Up to 5.5 kg: you hit every rep last time.';
    expect(text).toContain(line);
    expect(text.indexOf(line)).toBeGreaterThan(text.indexOf('Barbell Back Squat')); // under its own exercise
    // Once, like an exercise's title (textIn lists each text once per render layer): not under Jumping Jack too.
    expect(text.split(line)).toHaveLength(text.split('Barbell Back Squat').length);

    const plain = labels(await renderPage(legDay({ status: 'upcoming', canMarkDone: false })));
    expect(plain).not.toContain('last time');
  });

  it('a done day shows what she lifted against the target, with the length and volume', async () => {
    const results: StrengthDetailReply['results'] = {
      minutes: 32,
      volumeKg: 1240,
      exercises: [
        { id: 201, title: 'Jumping Jack', sets: [{ targetReps: 20, reps: null, weightKg: 0 }] },
        {
          id: 202,
          title: 'Barbell Back Squat',
          sets: [
            { targetReps: 10, reps: 10, weightKg: 8 },
            { targetReps: 10, reps: 10, weightKg: 8 },
            { targetReps: 10, reps: 0, weightKg: 0 },
          ],
        },
      ],
    };
    const text = labels(await renderPage(legDay({ status: 'done', canSkip: false, canMarkDone: false, results })));
    for (const line of [
      'What you lifted', 'Strength · 32 min · 1,240 kg lifted', 'Bodyweight · not counted',
      '2 × 10 of 10 reps @ 8 kg', '1 × 0 of 10 reps',
    ]) expect(text).toContain(line);
    expect(text).not.toContain('90 s rest'); // the plan's sets give way to hers
  });

  it("a done exercise opens its history, and the plan's exercises aren't buttons", async () => {
    const planned = await renderPage(legDay());
    expect(pressableLabelled(planned.root, 'Barbell Back Squat: your history')).toBeUndefined();

    const results: StrengthDetailReply['results'] = {
      minutes: 32,
      volumeKg: 80,
      exercises: [{ id: 202, title: 'Barbell Back Squat', sets: [{ targetReps: 10, reps: 10, weightKg: 8 }] }],
    };
    const done = await renderPage(legDay({ status: 'done', canSkip: false, canMarkDone: false, results }));
    act(() => pressableLabelled(done.root, 'Barbell Back Squat: your history').props.onPress());
    expect(mockPush).toHaveBeenCalledWith('/workout/exercise?id=202');
  });

  // [A7] Results without a length, volume or target: the planned length stays, no "0 kg lifted", reps alone.
  it('a done day with no length, volume or target from the GM2 falls back without inventing numbers', async () => {
    const results: StrengthDetailReply['results'] = {
      minutes: null,
      volumeKg: 0,
      exercises: [{ id: 202, title: 'Barbell Back Squat', sets: [{ targetReps: null, reps: 12, weightKg: 5 }] }],
    };
    const text = labels(await renderPage(legDay({ status: 'done', canSkip: false, canMarkDone: false, results })));
    expect(text).toContain('Strength · ~30 min');
    expect(text).toContain('1 × 12 reps @ 5 kg');
    expect(text).not.toContain('kg lifted');
  });

  it('Mark done saves the day, then reloads the page as done with nothing left to do', async () => {
    const tree = await renderPage(legDay());
    mockDone.mockResolvedValue({});
    mockFetch.mockResolvedValue(legDay({ status: 'done', canSkip: false, canMarkDone: false }));
    await act(async () => pressableLabelled(tree.root, 'Mark done').props.onPress());
    expect(mockDone).toHaveBeenCalledWith('legs-1');
    expect(mockStore.loadToday).toHaveBeenCalledTimes(1);
    expect(labels(tree)).toContain('Done');
    expect(labels(tree)).not.toContain('MARK');
    expect(labels(tree)).not.toContain('SKIP');
  });

  it('Skip saves her reason and goes back', async () => {
    const tree = await renderPage(legDay());
    mockSkip.mockResolvedValue({});
    act(() => pressableLabelled(tree.root, 'Skip workout').props.onPress());
    await act(async () => tree.root.findByType(SkipSheet).props.skip.confirm('too-busy'));
    expect(mockSkip).toHaveBeenCalledWith('legs-1', 'too-busy');
    expect(mockBack).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['exercises not written yet', legDay({ exercises: [] }), "Your coach hasn't written the exercises yet."],
    ['a past day', legDay({ status: 'past', canSkip: false }), 'Not marked done'],
    ['a day replaced since', new ServerError(404), "This strength day isn't in your plan any more"],
  ])('%s says so', async (_case, reply, line) => {
    expect(labels(await renderPage(reply))).toContain(line);
  });
});
