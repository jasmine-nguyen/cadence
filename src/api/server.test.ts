import { pausePlan, resumePlan, ServerError, skipWorkout, updateMe } from '@/api/server';
import { replyWith, restoreFetch } from '@/test-support/cognito';

jest.mock('@/config', () => ({
  cadenceConfig: { ...require('@/test-support/cognito').testConfigModule.cadenceConfig, apiUrl: 'https://api.test' },
}));
jest.mock('@/auth/session', () => ({ getIdToken: jest.fn(async () => 'id-token') }));

afterEach(restoreFetch);

// [A4] The skip the Workout screen sends: a POST of her reason, with her ID token, to the run's own address.
test('skipWorkout posts the reason as JSON to the run and returns the refreshed run', async () => {
  const fake = replyWith(200, { id: 'run 1', status: 'skipped', skipReason: 'too-busy' });

  const reply = await skipWorkout('run 1', 'too-busy');

  expect(reply).toEqual({ id: 'run 1', status: 'skipped', skipReason: 'too-busy' });
  const [url, init] = fake.mock.calls[0];
  expect(url).toMatch(/\/workouts\/run%201\/skip$/);
  expect(init.method).toBe('POST');
  expect(init.headers).toMatchObject({ 'Content-Type': 'application/json', Authorization: 'Bearer id-token' });
  expect(JSON.parse(init.body)).toEqual({ reason: 'too-busy' });
});

// [A5] A refused skip rejects with the server's status, so the screen can say "can't be skipped any more".
test('skipWorkout rejects a refused skip with a ServerError carrying the status', async () => {
  replyWith(409, { error: "can't skip this run" });

  await expect(skipWorkout('run-1', 'injury')).rejects.toMatchObject({ status: 409 });
  await expect(skipWorkout('run-1', 'injury')).rejects.toBeInstanceOf(ServerError);
});

test('[A8] a settings save is a JSON PATCH to /me with her login, and returns the saved profile', async () => {
  const fake = replyWith(200, { id: 'sub-1', units: 'mi' });

  await expect(updateMe({ units: 'mi', reminderTime: null })).resolves.toEqual({ id: 'sub-1', units: 'mi' });

  const [url, init] = fake.mock.calls[0];
  expect(url).toBe('https://api.test/me');
  expect(init.method).toBe('PATCH');
  expect(init.headers).toMatchObject({ 'Content-Type': 'application/json', Authorization: 'Bearer id-token' });
  expect(JSON.parse(init.body)).toEqual({ units: 'mi', reminderTime: null });
});

// Pause and Resume reach the real plan: a POST to the plan's address, replying with the refreshed plan.
test.each([
  ['pausePlan', () => pausePlan('2weeks'), '/plan/pause', { duration: '2weeks' }],
  ['resumePlan', () => resumePlan(), '/plan/resume', undefined],
])('%s posts to the plan and returns the refreshed plan', async (_name, call, path, body) => {
  const fake = replyWith(200, { status: 'active', today: '2026-11-30', resumedFrom: '2026-12-01' });

  await expect(call()).resolves.toMatchObject({ status: 'active', today: '2026-11-30' });

  const [url, init] = fake.mock.calls[0];
  expect(url).toBe(`https://api.test${path}`);
  expect(init.method).toBe('POST');
  expect(init.headers).toMatchObject({ Authorization: 'Bearer id-token' });
  expect(init.body ? JSON.parse(init.body) : undefined).toEqual(body);
});

test('a refused resume rejects with a ServerError carrying the 409', async () => {
  replyWith(409, { error: "can't resume" });

  await expect(resumePlan()).rejects.toMatchObject({ status: 409 });
  await expect(resumePlan()).rejects.toBeInstanceOf(ServerError);
});
