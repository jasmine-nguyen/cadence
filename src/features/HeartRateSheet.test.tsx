import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { StyleSheet, TextInput } from 'react-native';
import { HeartRateSheet } from '@/features/HeartRateSheet';
import { HeartRatePair } from '@/state/heartRate';
import { buttonsLabelled, textIn } from '@/test-support/rendered';
import { colors } from '@/theme';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);

function renderSheet(initial: HeartRatePair | null, { open = true }: { open?: boolean } = {}) {
  const onSave = jest.fn();
  let tree!: TestRenderer.ReactTestRenderer;
  let current = initial;
  let visible = open;
  const sheet = () => (
    <HeartRateSheet visible={visible} current={current} onDismiss={() => {}} onSave={onSave} />
  );
  act(() => {
    tree = TestRenderer.create(sheet());
  });
  const inputs = () => tree.root.findAllByType(TextInput);
  const values = () => inputs().map((i) => i.props.value);
  const type = (index: 0 | 1, text: string) => act(() => inputs()[index].props.onChangeText(text));
  const save = () => buttonsLabelled(tree, 'Save')[0];
  const show = (next: boolean) => {
    visible = next;
    act(() => tree.update(sheet()));
  };
  const reopen = () => {
    show(false);
    show(true);
  };
  /** A /me re-read landing with this saved pair (the sheet open or closed). */
  const savedBecomes = (pair: HeartRatePair | null) => {
    current = pair;
    act(() => tree.update(sheet()));
  };
  const text = () => textIn(tree.root);
  /** Whether each box (threshold, max) is drawn with the red error border. */
  const redBorders = () =>
    inputs().map((input) => {
      for (let node = input.parent; node; node = node.parent) {
        const style = StyleSheet.flatten(node.props.style);
        if (style && style.borderColor !== undefined) return style.borderColor === colors.red;
      }
      return false;
    });
  return { inputs, values, type, save, onSave, reopen, show, savedBecomes, text, redBorders };
}

// [A5] Settings → Heart rate saves the typed pair, saves both null when emptied, and won't save a half or bad pair.
test.each<[string, string, string, { lthrBpm: number | null; maxHrBpm: number | null } | null]>([
  ['a new pair', '160', '182', { lthrBpm: 160, maxHrBpm: 182 }],
  ['both emptied: back to effort targets', '', '', { lthrBpm: null, maxHrBpm: null }],
  ['half a pair', '160', '', null],
  ['threshold not below max', '182', '182', null], // every other hint: heartRate.test.ts
])('%s', (_case, lthr, maxHr, saved) => {
  const { type, save, onSave } = renderSheet({ lthrBpm: 153, maxHrBpm: 169 });
  type(0, lthr);
  type(1, maxHr);
  expect(save().props.disabled).toBe(saved === null);
  act(() => save().props.onPress());
  if (saved === null) expect(onSave).not.toHaveBeenCalled();
  else expect(onSave).toHaveBeenCalledWith(saved);
});

// [A6] Each opening starts from what's saved, not from what she typed and closed without saving.
test('the sheet opens on her saved values, and reopening drops unsaved typing', () => {
  const { inputs, type, reopen, onSave, save } = renderSheet({ lthrBpm: 153, maxHrBpm: 169 });
  expect(inputs().map((i) => i.props.value)).toEqual(['153', '169']);
  type(0, '99');
  reopen();
  expect(inputs().map((i) => i.props.value)).toEqual(['153', '169']);
  act(() => save().props.onPress());
  expect(onSave).toHaveBeenCalledWith({ lthrBpm: 153, maxHrBpm: 169 });
});

// A /me re-read while the sheet is open (another setting's save, focus, return to the front) never overwrites her typing.
test('typed values survive a /me re-read while the sheet is open, and closing then reopening shows the newer pair', () => {
  const { values, type, savedBecomes, save, onSave, reopen } = renderSheet({ lthrBpm: 153, maxHrBpm: 169 });
  type(0, '160');
  savedBecomes({ lthrBpm: 150, maxHrBpm: 170 });
  expect(values()).toEqual(['160', '169']);
  act(() => save().props.onPress());
  expect(onSave).toHaveBeenCalledWith({ lthrBpm: 160, maxHrBpm: 169 });

  reopen();
  expect(values()).toEqual(['150', '170']);
});

// Before /me has loaded the saved pair is unknown: the boxes fill from the latest pair when the sheet opens.
test('the boxes fill from the latest saved pair when the sheet opens, not before', () => {
  const { values, savedBecomes, show } = renderSheet(null, { open: false });
  savedBecomes({ lthrBpm: 153, maxHrBpm: 169 });
  show(true);
  expect(values()).toEqual(['153', '169']);

  show(false);
  savedBecomes({ lthrBpm: 155, maxHrBpm: 172 });
  show(true);
  expect(values()).toEqual(['155', '172']);
});

test('a /me reply landing after the sheet opened empty keeps what she started typing', () => {
  const { values, type, savedBecomes } = renderSheet(null);
  type(0, '16');
  savedBecomes({ lthrBpm: 153, maxHrBpm: 169 });
  expect(values()).toEqual(['16', '']);
});

// With a saved pair, "leave both empty" reads as if nothing would change: the note says how to clear them.
test.each<[string, HeartRatePair | null, string, string]>([
  ['a saved pair', { lthrBpm: 153, maxHrBpm: 169 }, 'Clear both boxes', 'Leave both empty'],
  ['nothing saved', null, 'Leave both empty', 'Clear both boxes'],
])('with %s the note says how to train by feel', (_case, saved, shown, hidden) => {
  const { text } = renderSheet(saved);
  expect(text()).toContain(shown);
  expect(text()).not.toContain(hidden);
});

// A bad value draws the box at fault in the red error border, with the reason under the pair.
test.each<[string, string, string, [boolean, boolean], string | null]>([
  ['threshold out of range', '99', '169', [true, false], 'Enter a threshold from 100 to 220'],
  ['max out of range', '153', '300', [false, true], 'Enter a max from 120 to 230'],
  ['not a whole number', '15a', '169', [true, false], 'Enter a whole number'],
  ['threshold not below max', '182', '182', [true, true], 'Threshold must be below max'],
  ['only the threshold filled', '153', '', [false, true], 'Enter both, or leave both empty'],
  ['a valid pair', '153', '169', [false, false], null],
  ['both empty', '', '', [false, false], null],
])('%s: red borders and the reason', (_case, lthr, maxHr, borders, reason) => {
  const { type, redBorders, text } = renderSheet({ lthrBpm: 153, maxHrBpm: 169 });
  type(0, lthr);
  type(1, maxHr);
  expect(redBorders()).toEqual(borders);
  if (reason) expect(text()).toContain(reason);
});
