import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import type { StrengthProgress } from '@/api/server';
import { pressableLabelled, textIn } from '@/test-support/rendered';
import { StrengthCard } from '@/features/insights/StrengthCard';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
const mockPush = jest.fn();
jest.mock('expo-router', () => ({ useRouter: () => ({ push: mockPush }) }));

const progress = (extra: Partial<StrengthProgress> = {}): StrengthProgress => ({
  dataReady: true,
  sessionsThisWeek: 1,
  volumeKgThisWeek: 148,
  weeks: [
    { start: '2026-11-23', volumeKg: 108, sessions: 1 },
    { start: '2026-11-30', volumeKg: 148, sessions: 1 },
  ],
  months: [
    { month: '2026-11', volumeKg: 158, sessions: 2 },
    { month: '2026-12', volumeKg: 148, sessions: 1 },
  ],
  gains: [],
  sessionsNeeded: 2,
  readyExercises: 0,
  ...extra,
});

const render = (data: StrengthProgress) => {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<StrengthCard data={data} />);
  });
  return tree;
};

describe('Strength card', () => {
  it('says how many more sessions a gain needs, then stays neutral once there are enough with no gain', () => {
    expect(textIn(render(progress()).root)).toContain('Progress shows after 2 more sessions of the same exercise');
    const enough = textIn(render(progress({ sessionsNeeded: 0, readyExercises: 1 })).root);
    expect(enough).toContain('Keep going: gains show as your weights or reps go up');
    expect(enough).not.toContain('Progress shows after');
  });

  it('opens a gain’s exercise page from its row', () => {
    const gain = { exerciseId: 202, title: 'Seated Row', from: { weightKg: 4, reps: 10 }, to: { weightKg: 6, reps: 10 }, weeks: 4 };
    const tree = render(progress({ gains: [gain], sessionsNeeded: 0, readyExercises: 1 }));
    const row = pressableLabelled(tree.root, 'Seated Row: 4 → 6 kg in 4 weeks');
    expect(row.props.accessibilityRole).toBe('button');
    act(() => row.props.onPress());
    expect(mockPush).toHaveBeenCalledWith('/workout/exercise?id=202');
  });

  it('switches the bars from weeks to months', () => {
    const tree = render(progress());
    expect(textIn(tree.root)).toContain('30 Nov');
    const monthsButton = tree.root.findAll(
      (n) => n.props.accessibilityRole === 'button' && typeof n.props.onPress === 'function' && textIn(n).includes('Months'),
    )[0];
    act(() => monthsButton.props.onPress());
    const months = textIn(tree.root);
    expect(months).toContain('Dec');
    expect(months).not.toContain('30 Nov');
    expect(months).toContain('2 sessions');
  });
});
