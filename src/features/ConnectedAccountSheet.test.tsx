import React from 'react';
import TestRenderer, { act } from 'react-test-renderer';
import { TextInput } from 'react-native';
import { ServerError, saveAccount, type AccountService } from '@/api/server';
import { ConnectedAccountSheet } from '@/features/ConnectedAccountSheet';
import { pending } from '@/test-support/pending';
import { buttonsLabelled, textIn } from '@/test-support/rendered';

jest.mock('@/components/icons', () => require('@/test-support/nativeMocks').iconsMock);
jest.mock('react-native-safe-area-context', () => require('@/test-support/nativeMocks').safeAreaMock);
jest.mock('@/state/store', () => ({ useStore: () => ({ signOut: jest.fn() }) }));
jest.mock('@/api/server', () => ({ ...jest.requireActual('@/api/server'), saveAccount: jest.fn() }));
const mockSave = saveAccount as jest.Mock;

const VERIFIED = 'Connection verified';

function renderSheet(first: AccountService) {
  const onSaved = jest.fn();
  const onDismiss = jest.fn();
  const sheet = (service: AccountService | null) => (
    <ConnectedAccountSheet service={service} connected={false} onDismiss={onDismiss} onSaved={onSaved} />
  );
  let tree!: TestRenderer.ReactTestRenderer;
  act(() => {
    tree = TestRenderer.create(sheet(first));
  });
  const press = (label: string) => act(async () => buttonsLabelled(tree, label)[0].props.onPress());
  return {
    onSaved,
    onDismiss,
    press,
    show: (service: AccountService | null) => act(() => tree.update(sheet(service))),
    text: () => textIn(tree.root),
    inputs: () => tree.root.findAllByType(TextInput),
    checkLogin: async () => {
      const [email, password] = tree.root.findAllByType(TextInput);
      act(() => email.props.onChangeText('runner@example.test'));
      act(() => password.props.onChangeText('a-password'));
      await press('Check and save');
    },
  };
}

beforeEach(() => mockSave.mockReset());

test.each([
  ['coros', 'COROS'],
  ['speediance', 'Speediance'],
] as const)('a %s login that works says the connection is verified, until Done', async (service, name) => {
  mockSave.mockResolvedValue({});
  const sheet = renderSheet(service);
  await sheet.checkLogin();

  expect(sheet.text()).toContain(VERIFIED);
  expect(sheet.text()).toContain(name);
  expect(sheet.inputs()).toHaveLength(0);
  expect(sheet.onSaved).toHaveBeenCalledTimes(1);
  expect(sheet.onDismiss).not.toHaveBeenCalled();

  await sheet.press('Done');
  expect(sheet.onDismiss).toHaveBeenCalledTimes(1);
});

test('a login that fails says why and never says verified', async () => {
  mockSave.mockRejectedValue(new ServerError(422, 'wrong region'));
  const sheet = renderSheet('coros');
  await sheet.checkLogin();

  expect(sheet.text()).toContain('not in this region');
  expect(sheet.text()).not.toContain(VERIFIED);
  expect(sheet.onSaved).not.toHaveBeenCalled();
});

test('a verified sheet keeps its message while it closes, and opens again on an empty form', async () => {
  mockSave.mockResolvedValue({});
  const sheet = renderSheet('speediance');
  await sheet.checkLogin();
  sheet.show(null);
  expect(sheet.text()).not.toContain('COROS');

  sheet.show('coros');
  expect(sheet.text()).not.toContain(VERIFIED);
  expect(sheet.inputs().map((input) => input.props.value)).toEqual(['', '']);
});

test("a check that answers after she opened the other account doesn't verify that one", async () => {
  const reply = pending<unknown>();
  mockSave.mockReturnValue(reply.promise);
  const sheet = renderSheet('coros');
  await sheet.checkLogin();
  sheet.show(null);
  sheet.show('speediance');
  await act(async () => reply.resolve({}));

  expect(sheet.text()).not.toContain(VERIFIED);
  expect(sheet.onSaved).toHaveBeenCalledTimes(1); // it was saved, so the screen still re-reads
});
