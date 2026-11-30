import { ServerError, skipWorkout } from '@/api/server';
import { replyWith, restoreFetch } from '@/test-support/fakeFetch';

jest.mock('@/auth/session', () => ({ getIdToken: jest.fn().mockResolvedValue('id-token') }));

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
