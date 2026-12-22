import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { StepBlock } from '@/features/workout/WorkoutSteps';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('expo-linear-gradient', () => ({ LinearGradient: 'LinearGradient' }));

describe('StepBlock', () => {
  it.each([
    // [case, run band, walk band, each line under the repeat strip]
    ['with heart-rate values', '122–137 bpm', '90–120 bpm', ['Easy run', '1 min · 122–137 bpm', 'Easy walk', '2 min · 90–120 bpm']],
    ['without heart-rate values', undefined, undefined, ['Easy run', '1 min', 'Easy walk', '2 min']],
  ] as const)('a repeat reads "Repeat 8 times" over each named step %s', (_case, runBand, walkBand, lines) => {
    let tree!: TestRenderer.ReactTestRenderer;
    act(() => {
      tree = TestRenderer.create(
        <StepBlock
          block={{
            index: 2,
            header: 'repeat',
            repeat: 8,
            steps: [
              { name: 'Easy run', label: '1 min', detail: runBand, kind: 'run' },
              { name: 'Easy walk', label: '2 min', detail: walkBand, kind: 'walk' },
            ],
          }}
        />,
      );
    });
    const texts = tree.root.findAll((n) => typeof n.type === 'string' && typeof n.props.children === 'string');
    expect(texts.map((n) => n.props.children)).toEqual(['Repeat 8 times', ...lines]); // no RUN/WALK: the name says it
  });
});
