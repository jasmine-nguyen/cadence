import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { StepBlock } from '@/features/workout/WorkoutSteps';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('expo-linear-gradient', () => ({ LinearGradient: 'LinearGradient' }));

describe('StepBlock', () => {
  it.each([
    // [case, the run's line, the walk's line]
    ['with heart-rate values', '1 min · 122–137 bpm', '2 min · 90–120 bpm'],
    ['without heart-rate values', '1 min', '2 min'],
  ] as const)('a repeat reads "Repeat 8 times" over each named step %s', (_case, run, walk) => {
    let tree!: TestRenderer.ReactTestRenderer;
    act(() => {
      tree = TestRenderer.create(
        <StepBlock
          block={{
            index: 2,
            header: 'repeat',
            repeat: 8,
            steps: [
              { name: 'Easy run', detail: run, kind: 'run' },
              { name: 'Easy walk', detail: walk, kind: 'walk' },
            ],
          }}
        />,
      );
    });
    const texts = tree.root.findAll((n) => typeof n.type === 'string' && typeof n.props.children === 'string');
    expect(texts.map((n) => n.props.children)).toEqual(['Repeat 8 times', 'Easy run', run, 'Easy walk', walk]);
  });
});
