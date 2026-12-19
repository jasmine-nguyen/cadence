import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { TextInput } from 'react-native';
import { HeartRateSheet } from '@/features/HeartRateSheet';
import { HeartRatePair } from '@/state/heartRate';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);

function renderSheet(current: HeartRatePair | null) {
  const onSave = jest.fn();
  let tree!: TestRenderer.ReactTestRenderer;
  const sheet = (visible: boolean) => (
    <HeartRateSheet visible={visible} current={current} onDismiss={() => {}} onSave={onSave} />
  );
  act(() => {
    tree = TestRenderer.create(sheet(true));
  });
  const inputs = () => tree.root.findAllByType(TextInput);
  const type = (index: 0 | 1, text: string) => act(() => inputs()[index].props.onChangeText(text));
  const save = () =>
    tree.root.findAll(
      (n) =>
        n.props.accessibilityRole === 'button' &&
        typeof n.props.onPress === 'function' &&
        n.findAll((c) => (c.type as unknown) === 'Text' && [c.props.children].flat().join('') === 'Save').length > 0,
      { deep: false },
    )[0];
  const reopen = () => {
    act(() => tree.update(sheet(false)));
    act(() => tree.update(sheet(true)));
  };
  return { inputs, type, save, onSave, reopen };
}

// [A5] Settings → Heart rate saves the typed pair, saves both null when emptied, and won't save a half or bad pair.
test.each<[string, string, string, { lthrBpm: number | null; maxHrBpm: number | null } | null]>([
  ['a new pair', '160', '182', { lthrBpm: 160, maxHrBpm: 182 }],
  ['both emptied: back to effort targets', '', '', { lthrBpm: null, maxHrBpm: null }],
  ['half a pair', '160', '', null],
  ['threshold not below max', '182', '182', null],
  ['out of range', '99', '182', null],
  ['a decimal', '160.5', '182', null],
])('%s', (_case, lthr, maxHr, saved) => {
  const { type, save, onSave } = renderSheet({ lthrBpm: 153, maxHrBpm: 169 });
  type(0, lthr);
  type(1, maxHr);
  expect(save().props.accessibilityState.disabled).toBe(saved === null);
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
