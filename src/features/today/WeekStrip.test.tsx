import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { StyleSheet } from 'react-native';
import { WeekStrip } from '@/features/today/WeekStrip';
import type { WeekDay } from '@/state/types';
import { colors } from '@/theme';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);

it.each<[string, Pick<WeekDay, 'dot' | 'dotFor'>, string | undefined]>([
  ['a run to do', { dot: 'scheduled', dotFor: 'run' }, colors.accentCyan],
  ['strength to do', { dot: 'scheduled', dotFor: 'strength' }, colors.gold],
  ["today's strength", { dot: 'today', dotFor: 'strength' }, colors.gold],
  ['a done run', { dot: 'done', dotFor: 'run' }, colors.accentGreen],
  ['done strength', { dot: 'done', dotFor: 'strength' }, colors.accentGreen],
  ['an older server, which never says which', { dot: 'scheduled' }, colors.accentCyan],
  ['a rest day', {}, undefined],
])('colours the dot for %s', (_case, dot, colour) => {
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(<WeekStrip week={[{ weekday: 'TUE', date: 29, ...dot }]} variant="planned" />);
  });
  const dots = tree.root
    .findAll((n) => (n.type as unknown) === 'View')
    .map((n) => StyleSheet.flatten(n.props.style))
    .filter((style) => style?.width === 8);
  expect(dots.map((style) => style.backgroundColor)).toEqual([colour]);
});
