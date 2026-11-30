import {
  fetchPlanGeneration,
  pausePlan,
  resumePlan,
  ServerError,
  skipWorkout,
  startPlanGeneration,
  updateMe,
} from '@/api/server';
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

const planGenerationBody = {
  profile: { age: 34, sex: 'female' as const },
  background: { ability: 'new' as const, runsPerWeekNow: 2, injuries: ['knee' as const] },
  goal: { type: '5k' as const, runDays: 4, strengthDays: 0 },
};

// Build my plan starts the server's build with her answers; the Generating screen then follows its progress.
test.each([
  ['startPlanGeneration', () => startPlanGeneration(planGenerationBody), 'POST', planGenerationBody, 202],
  ['fetchPlanGeneration', () => fetchPlanGeneration(), undefined, undefined, 200],
])('%s calls /plan/generate with her login and returns the build', async (_name, call, method, body, status) => {
  const fake = replyWith(status, { id: 'run-1', status: 'running', step: 'paces' });

  await expect(call()).resolves.toEqual({ id: 'run-1', status: 'running', step: 'paces' });

  const [url, init] = fake.mock.calls[0];
  expect(url).toBe('https://api.test/plan/generate');
  expect(init.method).toBe(method);
  expect(init.headers).toMatchObject({ Authorization: 'Bearer id-token' });
  expect(init.body ? JSON.parse(init.body) : undefined).toEqual(body);
});

// A refused build says why (a plan exists vs. one already running); a non-JSON error body still rejects cleanly.
test.each([
  ['a 409 plan exists', 409, async () => ({ error: 'plan exists' }), 'plan exists'],
  ['a 409 already building', 409, async () => ({ error: 'already building' }), 'already building'],
  [
    'a non-JSON 500',
    500,
    async () => {
      throw new SyntaxError('Unexpected token <');
    },
    undefined,
  ],
])('a build start refused with %s rejects with its status and code', async (_kind, status, json, code) => {
  globalThis.fetch = jest.fn().mockResolvedValue({ ok: false, status, json }) as unknown as typeof fetch;

  const error = await startPlanGeneration(planGenerationBody).catch((e: unknown) => e);

  expect(error).toBeInstanceOf(ServerError);
  expect(error).toMatchObject({ status });
  expect((error as ServerError).code).toBe(code);
});

test('a refused resume rejects with a ServerError carrying the 409', async () => {
  replyWith(409, { error: "can't resume" });

  await expect(resumePlan()).rejects.toMatchObject({ status: 409 });
  await expect(resumePlan()).rejects.toBeInstanceOf(ServerError);
});
