import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { fetchPaceEstimate, ServerError } from '@/api/server';
import { Button, OptionCard, SegmentedControl } from '@/components';
import { PlanPaceSheet } from '@/features/plan/PlanPaceSheet';
import type { Progression } from '@/state/planProgression';

jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
jest.mock('expo-router', () => require('@/test-support/nativeMocks').focusedRouterMock);
jest.mock('@/api/server', () => ({
  ...jest.requireActual('@/api/server'),
  fetchPaceEstimate: jest.fn(),
}));
const mockSignOut = jest.fn(async () => {});
jest.mock('@/state/store', () => ({ useStore: () => ({ signOut: mockSignOut }) }));

const mockEstimate = fetchPaceEstimate as jest.MockedFunction<typeof fetchPaceEstimate>;
type PaceEstimate = Awaited<ReturnType<typeof fetchPaceEstimate>>;

beforeEach(() => {
  jest.clearAllMocks();
  mockEstimate.mockResolvedValue({ hasGoalDate: false });
});

function renderSheet(progression: Progression, maxRunMin: number | null, onSave = jest.fn(), startVisible = true) {
  const onHoldWeek = jest.fn();
  const sheet = (visible: boolean) => (
    <PlanPaceSheet
      visible={visible}
      progression={progression}
      maxRunMin={maxRunMin}
      onDismiss={() => {}}
      onHoldWeek={onHoldWeek}
      onSave={onSave}
    />
  );
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(sheet(startVisible));
  });
  const pickPace = (title: string) =>
    act(() => tree.root.findAllByType(OptionCard).find((c) => c.props.title === title)!.props.onPress());
  const pickCap = (value: string) => act(() => tree.root.findByType(SegmentedControl).props.onChange(value));
  const button = (label: string) => tree.root.findAllByType(Button).find((b) => b.props.label === label)!;
  const save = () => button('Change intensity');
  const holdWeek = () => button('Ease next week only');
  const reopen = () => {
    act(() => tree.update(sheet(false)));
    act(() => tree.update(sheet(true)));
  };
  const open = () => act(() => tree.update(sheet(true)));
  return { tree, pickPace, pickCap, save, holdWeek, reopen, open, onSave, onHoldWeek };
}

// [A1] The sheet opens on the plan's own pace and cap; Change intensity is off until she changes one.
test('the sheet opens on the plan pace and cap, and Change intensity stays off until something changes', () => {
  const { tree, pickPace, pickCap, save } = renderSheet('habit', 45);
  const selected = tree.root.findAllByType(OptionCard).filter((c) => c.props.selected);
  expect(selected.map((c) => c.props.title)).toEqual(['Go gently']);
  expect(tree.root.findByType(SegmentedControl).props.value).toBe('45');
  expect(save().props.disabled).toBe(true);

  pickPace('Balanced');
  expect(save().props.disabled).toBe(false);
  pickPace('Go gently'); // back to the plan's own: nothing to change
  expect(save().props.disabled).toBe(true);
  pickCap('60');
  expect(save().props.disabled).toBe(false);
});

// [A2] Saving sends the picked pace and cap as the server takes them: minutes, or null for No limit.
test.each([
  // [plan's pace, plan's cap, picked pace title, picked cap choice, sent pace, sent cap]
  ['balanced', null, 'Go gently', '45', 'habit', 45],
  ['habit', 60, 'Reach my goal by the date', 'none', 'goal_date', null],
  ['balanced', 30, null, '90', 'balanced', 90],
] as const)('a %s plan (cap %s) saved as %s / %s sends the picked values', (pace, cap, title, choice, sentPace, sentCap) => {
  const { pickPace, pickCap, save, onSave } = renderSheet(pace, cap);
  if (title) pickPace(title);
  pickCap(choice);
  act(() => save().props.onPress());
  expect(onSave).toHaveBeenCalledWith(sentPace, sentCap);
});

// Easing just next week is its own action: ready without a pick, and it never saves the picked pace.
test('Ease next week only asks for the hold and saves no pace', () => {
  const { pickPace, holdWeek, onHoldWeek, onSave } = renderSheet('balanced', null);
  pickPace('Go gently');
  act(() => holdWeek().props.onPress());
  expect(onHoldWeek).toHaveBeenCalledTimes(1);
  expect(onSave).not.toHaveBeenCalled();
});

// [A3] A pick she closed without saving doesn't come back: reopening shows the plan's pace again.
test('reopening the sheet after closing it unsaved shows the plan pace again', () => {
  const { tree, pickPace, pickCap, save, reopen } = renderSheet('balanced', null);
  pickPace('Go gently');
  pickCap('30');
  reopen();
  const selected = tree.root.findAllByType(OptionCard).filter((c) => c.props.selected);
  expect(selected.map((c) => c.props.title)).toEqual(['Balanced']);
  expect(tree.root.findByType(SegmentedControl).props.value).toBe('none');
  expect(save().props.disabled).toBe(true);
});

// [A4] On a plan with a goal date, the sheet says whether the picked pace still makes it, asking again for each pick.
// No goal date, or a failed read, shows no line at all.
test.each([
  // [case, `POST /plan/pace/estimate` reply for the picked pace (or a failure), line shown (null: none)]
  ['on track', { hasGoalDate: true, fits: true, weeksLate: 0, readyBy: '2027-03-14' }, 'Still on track for your goal date'],
  ['3 weeks late', { hasGoalDate: true, fits: false, weeksLate: 3, readyBy: '2027-04-04' }, 'About 3 weeks after your goal date'],
  ['1 week late', { hasGoalDate: true, fits: false, weeksLate: 1, readyBy: '2027-03-21' }, 'About 1 week after your goal date'],
  ['no goal date', { hasGoalDate: false }, null],
  ['the read failed', new ServerError(503), null],
] as const)('the pace sheet goal-date line: %s', async (_case, reply, line) => {
  const shownText = (tree: TestRenderer.ReactTestRenderer) => JSON.stringify(tree.toJSON());
  const { tree, pickPace } = renderSheet('balanced', null);
  await act(async () => {});
  expect(mockEstimate).toHaveBeenLastCalledWith('balanced');
  expect(shownText(tree)).not.toMatch(/goal date/);

  if (reply instanceof ServerError) mockEstimate.mockRejectedValue(reply);
  else mockEstimate.mockResolvedValue(reply as PaceEstimate);
  pickPace('Go gently');
  await act(async () => {});

  expect(mockEstimate).toHaveBeenLastCalledWith('habit');
  if (line) expect(shownText(tree)).toContain(line);
  else expect(shownText(tree)).not.toMatch(/goal date/);
});

// [A6] The closed sheet asks the server nothing; opening it asks for the plan's own pace.
test('the goal-date guide is asked for only while the sheet is open', async () => {
  const { open } = renderSheet('balanced', null, jest.fn(), false);
  await act(async () => {});
  expect(mockEstimate).not.toHaveBeenCalled();
  open();
  await act(async () => {});
  expect(mockEstimate).toHaveBeenCalledTimes(1);
  expect(mockEstimate).toHaveBeenCalledWith('balanced');
});

// [A7] While a new pick's guide loads, the previous pick's line is hidden, and a slow reply for an earlier pick never
// replaces the newest pick's line.
test('the goal-date line always belongs to the pace picked now', async () => {
  const shownText = (tree: TestRenderer.ReactTestRenderer) => JSON.stringify(tree.toJSON());
  mockEstimate.mockResolvedValue({ hasGoalDate: true, fits: true, weeksLate: 0, readyBy: '2027-03-14' });
  const { tree, pickPace } = renderSheet('balanced', null);
  await act(async () => {});
  expect(shownText(tree)).toContain('Still on track for your goal date');

  let answerGently!: (reply: PaceEstimate) => void;
  mockEstimate.mockReturnValueOnce(new Promise((resolve) => { answerGently = resolve; }));
  pickPace('Go gently');
  await act(async () => {});
  expect(shownText(tree)).not.toMatch(/goal date/); // Balanced's line isn't Go gently's

  mockEstimate.mockResolvedValueOnce({ hasGoalDate: true, fits: false, weeksLate: 2, readyBy: '2027-03-28' });
  pickPace('Balanced');
  await act(async () => {});
  expect(shownText(tree)).toContain('About 2 weeks after your goal date');

  await act(async () => answerGently({ hasGoalDate: true, fits: true, weeksLate: 0, readyBy: '2027-03-14' }));
  expect(shownText(tree)).toContain('About 2 weeks after your goal date');
  expect(shownText(tree)).not.toContain('Still on track');
});
