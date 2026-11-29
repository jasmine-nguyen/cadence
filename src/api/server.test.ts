import { updateMe } from '@/api/server';

jest.mock('@/config', () => ({
  cadenceConfig: { region: 'ap-southeast-2', userPoolClientId: 'test-client', apiUrl: 'https://api.test', userPoolId: 'ap-southeast-2_test' },
}));
jest.mock('@/auth/session', () => ({ getIdToken: jest.fn(async () => 'id-token') }));

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

function replyWith(body: object) {
  const fake = jest.fn().mockResolvedValue({ ok: true, status: 200, json: async () => body });
  globalThis.fetch = fake as unknown as typeof fetch;
  return fake;
}

test('[A8] a settings save is a JSON PATCH to /me with her login, and returns the saved profile', async () => {
  const fake = replyWith({ id: 'sub-1', units: 'mi' });

  await expect(updateMe({ units: 'mi', reminderTime: null })).resolves.toEqual({ id: 'sub-1', units: 'mi' });

  const [url, init] = fake.mock.calls[0];
  expect(url).toBe('https://api.test/me');
  expect(init.method).toBe('PATCH');
  expect(init.headers).toMatchObject({ 'Content-Type': 'application/json', Authorization: 'Bearer id-token' });
  expect(JSON.parse(init.body)).toEqual({ units: 'mi', reminderTime: null });
});
